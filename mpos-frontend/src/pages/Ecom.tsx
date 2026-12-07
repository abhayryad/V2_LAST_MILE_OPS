import { useEffect, useMemo, useRef, useState } from "react";
import type { Me } from "../lib/api";
import { ECOM_STATUSES, ecom, NEXT_ACTIONS, type EcomAction, type EcomOrder, type EcomOrderRow, type EcomStatus } from "../lib/ecom";
import { useAsync } from "../lib/hooks";
import { fmtMoney } from "../lib/format";
import "./ecom.css";

const ENV_KEY = "mpos-ecom-env";
const REFRESH_MS = 30_000;

const STATUS_HINT: Record<EcomStatus, string> = {
  NEW: "waiting for the store",
  ACCEPTED: "to bill in MPOS",
  BILLED: "to hand over",
  DELIVERED: "done",
  REJECTED: "not fulfilled",
};

const money = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : fmtMoney(Number(v)));
const text = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));
const when = (v: unknown) => (v ? String(v).replace("T", " ").slice(0, 16) : "—");
const today = () => new Date().toISOString().slice(0, 10);

/** E-com: orders from the vendor portals (UT, GH) in the V2 Dispatch tables. The store accepts,
 *  bills in MPOS (bill no / date / amount), then delivers; or rejects with a reason. */
export function Ecom({ me }: { me: Me }) {
  const [env, setEnv] = useState(() => localStorage.getItem(ENV_KEY) || "test");
  const [store, setStore] = useState(() => (me.locations.includes("HO") || me.is_admin ? "" : me.locations[0] ?? ""));
  const [status, setStatus] = useState<EcomStatus | "">("");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const ho = me.is_admin || me.locations.includes("HO");

  const info = useAsync((s) => ecom.info(env, s), [env]);
  const stores = useAsync((s) => ecom.stores(env, s), [env]);
  const orders = useAsync((s) => ecom.orders(env, store, s), [env, store]);

  useEffect(() => {
    const t = setInterval(orders.reload, REFRESH_MS);
    return () => clearInterval(t);
  }, [orders.reload]);

  const changeEnv = (e: string) => {
    localStorage.setItem(ENV_KEY, e);
    setEnv(e);
    setOpen(null);
  };

  const all = orders.data ?? [];
  const counts = useMemo(() => {
    const c = Object.fromEntries(ECOM_STATUSES.map((s) => [s, 0])) as Record<EcomStatus, number>;
    for (const o of all) c[o.ORDER_STATUS] = (c[o.ORDER_STATUS] ?? 0) + 1;
    return c;
  }, [all]);
  const openValue = all
    .filter((o) => o.ORDER_STATUS === "NEW" || o.ORDER_STATUS === "ACCEPTED")
    .reduce((a, o) => a + Number(o.ORDER_VALUE ?? 0), 0);

  const needle = search.trim().toLowerCase();
  const shown = all.filter(
    (o) =>
      (!status || o.ORDER_STATUS === status) &&
      (!needle ||
        [o.SALES_ORDER_CODE, o.DISPLAY_ORDER_CODE, o.CUSTOMER_NAME, o.MPOS_BILL_NO, o.SHIP_TO_CITY, o.SHIP_TO_PINCODE]
          .some((v) => v && String(v).toLowerCase().includes(needle))),
  );

  const storeList = (stores.data ?? []).filter((s) => ho || me.locations.includes(s.STORE_CODE));
  const error = info.error ?? orders.error;
  const envs = info.data?.envs.length ? info.data.envs : [{ env, schema: "" }];

  return (
    <div className={orders.loading ? "loading" : undefined}>
      <header className="page-head ecom-head">
        <div>
          <div className="crumb">E-com ›</div>
          <h1>E-com Orders</h1>
          <div className="sub">
            {info.data
              ? `V2 Dispatch · ${info.data.schema} tables · vendors ${info.data.vendors.join(", ")}`
              : error
                ? "V2 Dispatch API"
                : "Connecting…"}
          </div>
        </div>
      </header>

      <div className="filters">
        <label>
          Tables
          <select value={env} onChange={(e) => changeEnv(e.target.value)}>
            {envs.map((e) => (
              <option key={e.env} value={e.env}>
                {e.env}
                {e.schema ? ` (${e.schema})` : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          Store
          <select value={store} onChange={(e) => { setStore(e.target.value); setOpen(null); }}>
            {ho && <option value="">All stores</option>}
            {storeList.map((s) => (
              <option key={s.STORE_CODE} value={s.STORE_CODE}>
                {s.STORE_CODE}
                {s.STORE_NAME ? ` · ${s.STORE_NAME}` : ""}
                {s.NEW_ORDERS ? ` (${s.NEW_ORDERS} new)` : ""}
              </option>
            ))}
          </select>
        </label>
        <input
          type="search"
          className="ecom-search"
          placeholder="Order, customer, bill no, city…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Search orders"
        />
        <span className="spacer" />
        <button type="button" onClick={() => { orders.reload(); stores.reload(); }} disabled={orders.loading}>
          ↻ Refresh
        </button>
      </div>

      {error && (
        <div className="err" role="alert">
          {error}
          {orders.error && " · start it with: python -m uvicorn app.main:app --port 8010"}
        </div>
      )}
      {info.data && !info.data.billing_ready && (
        <div className="notice">Store actions are off: run sql/sqlserver_01_create_tables.sql on the {info.data.schema} tables first.</div>
      )}
      {notice && (
        <div className="notice" role="status">
          {notice}
        </div>
      )}

      <div className="tiles ecom-tiles">
        {ECOM_STATUSES.map((s) => (
          <button
            key={s}
            type="button"
            className={`tile ecom-tile${status === s ? " on" : ""}`}
            aria-pressed={status === s}
            onClick={() => setStatus(status === s ? "" : s)}
          >
            <div className="tile-label">
              <i className={`dot st-${s}`} /> {s.charAt(0) + s.slice(1).toLowerCase()}
            </div>
            <div className="tile-value">{counts[s]}</div>
            <div className="tile-note">{STATUS_HINT[s]}</div>
          </button>
        ))}
      </div>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>{status ? `${status.charAt(0) + status.slice(1).toLowerCase()} orders` : "All orders"}</h2>
            <div className="hint">
              {shown.length} of {all.length} shown · open order value {fmtMoney(openValue)} · latest 500 · refreshes every 30 s
            </div>
          </div>
          {status && (
            <button type="button" className="ghost" onClick={() => setStatus("")}>
              Show all
            </button>
          )}
        </div>
        {orders.data && shown.length === 0 && (
          <div className="empty">{all.length ? "No orders match" : "No e-com orders for this selection yet"}</div>
        )}
        {shown.length > 0 && (
          <div className="table-scroll">
            <table className="ecom-table">
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Vendor</th>
                  <th>Store</th>
                  <th>Ordered</th>
                  <th>Customer</th>
                  <th>Ship to</th>
                  <th className="num">Lines</th>
                  <th className="num">Value</th>
                  <th>Payment</th>
                  <th>Status</th>
                  <th>MPOS bill</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((o) => (
                  <OrderRow key={o.SALES_ORDER_CODE} o={o} onOpen={() => setOpen(o.SALES_ORDER_CODE)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {open && (
        <OrderDialog
          env={env}
          code={open}
          staff={me.full_name || me.username}
          billingReady={!!info.data?.billing_ready}
          onClose={() => setOpen(null)}
          onChanged={(msg) => {
            setNotice(msg);
            orders.reload();
            stores.reload();
          }}
        />
      )}
    </div>
  );
}

function OrderRow({ o, onOpen }: { o: EcomOrderRow; onOpen: () => void }) {
  return (
    <tr className="click-row" tabIndex={0} onClick={onOpen} onKeyDown={(e) => e.key === "Enter" && onOpen()}>
      <td>
        <div className="strong">{o.SALES_ORDER_CODE}</div>
        {o.DISPLAY_ORDER_CODE && o.DISPLAY_ORDER_CODE !== o.SALES_ORDER_CODE && <div className="muted">{o.DISPLAY_ORDER_CODE}</div>}
      </td>
      <td>{o.VENDOR_NAME}</td>
      <td>{text(o.STORE_CODE)}</td>
      <td>
        {text(o.DISPLAY_ORDER_DATE)} <span className="muted">{o.DISPLAY_ORDER_TIME?.slice(0, 5) ?? ""}</span>
      </td>
      <td>{text(o.CUSTOMER_NAME)}</td>
      <td>
        {text(o.SHIP_TO_CITY)} <span className="muted">{o.SHIP_TO_PINCODE ?? ""}</span>
      </td>
      <td className="num">{o.LINES ?? 0}</td>
      <td className="num">{money(o.ORDER_VALUE)}</td>
      <td>{o.IS_COD ? <span className="pill cod">COD</span> : text(o.PAYMENT_INSTRUMENT)}</td>
      <td>
        <StatusPill s={o.ORDER_STATUS} />
      </td>
      <td>{text(o.MPOS_BILL_NO)}</td>
    </tr>
  );
}

const StatusPill = ({ s }: { s: string }) => <span className={`pill st-${s}`}>{s}</span>;

function OrderDialog(props: {
  env: string;
  code: string;
  staff: string;
  billingReady: boolean;
  onClose: () => void;
  onChanged: (msg: string) => void;
}) {
  const { env, code, staff, billingReady, onClose, onChanged } = props;
  const ref = useRef<HTMLDialogElement>(null);
  const order = useAsync((s) => ecom.order(env, code, s), [env, code]);
  const [form, setForm] = useState<EcomAction | null>(null);

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  const o: EcomOrder | null = order.data;
  const h = o?.head;
  const itemsTotal = (o?.items ?? []).reduce(
    (a, i) => a + ["SALE_VALUE", "CGST_VALUE", "SGST_VALUE", "IGST_VALUE"].reduce((b, k) => b + Number(i[k] ?? 0), 0),
    0,
  );

  return (
    <dialog ref={ref} className="ecom-dialog" onClose={onClose} aria-label={`Order ${code}`}>
      <div className="dlg-head">
        <div>
          <h2>
            Order {code} {h && <StatusPill s={h.ORDER_STATUS} />}
          </h2>
          <div className="hint">
            {h ? `${text(h.VENDOR_NAME)} · store ${text(h.STORE_CODE)}${h.STORE_NAME ? ` ${h.STORE_NAME}` : ""} · ordered ${text(h.DISPLAY_ORDER_DATE)} ${text(h.DISPLAY_ORDER_TIME)}` : "Loading…"}
          </div>
        </div>
        <button type="button" className="ghost" onClick={() => ref.current?.close()} aria-label="Close">
          ✕
        </button>
      </div>

      {order.error && <div className="err">{order.error}</div>}

      {o && h && (
        <div className="ecom-body">
          {billingReady && NEXT_ACTIONS[h.ORDER_STATUS].length > 0 && (
            <div className="ecom-actions">
              {NEXT_ACTIONS[h.ORDER_STATUS].map((a) => (
                <button
                  key={a}
                  type="button"
                  className={a === "REJECT" ? "danger" : form === a || form === null ? "primary" : undefined}
                  aria-pressed={form === a}
                  onClick={() => setForm(form === a ? null : a)}
                >
                  {ACTION_LABEL[a]}
                </button>
              ))}
            </div>
          )}
          {form && (
            <ActionForm
              action={form}
              suggestedAmount={itemsTotal + Number(h.SHIPPING_CHARGES ?? 0) + Number(h.COD_CHARGES ?? 0) + Number(h.GIFTWRAP_CHARGES ?? 0)}
              onCancel={() => setForm(null)}
              onSubmit={async (extra) => {
                await ecom.act(env, code, { action: form, staff, ...extra });
                setForm(null);
                order.reload();
                onChanged(`${code}: ${ACTION_DONE[form]} by ${staff}`);
              }}
            />
          )}

          <div className="ecom-grid">
            <Facts
              title="Order"
              rows={[
                ["Display code", h.DISPLAY_ORDER_CODE],
                ["Channel", h.CHANNEL],
                ["Customer", h.CUSTOMER_NAME],
                ["Customer code", h.CUSTOMER_CODE],
                ["Email", h.NOTIFICATION_EMAIL],
                ["Payment", h.IS_COD ? "Cash on delivery" : h.PAYMENT_INSTRUMENT],
                ["Pick from store", h.PICK_FROM_STORE],
              ]}
            />
            <Facts
              title="Ship to"
              rows={[
                ["Name", o.address?.SHIP_TO_NAME],
                ["Address", o.address?.SHIP_TO_ADDRESSLINE],
                ["City", o.address?.SHIP_TO_CITY],
                ["State", o.address?.SHIP_TO_STATE],
                ["Pincode", o.address?.SHIP_TO_PINCODE],
                ["Phone", o.address?.SHIP_TO_PHONE],
              ]}
            />
            <Facts
              title="MPOS bill"
              rows={[
                ["Bill no", h.MPOS_BILL_NO],
                ["Bill date", h.MPOS_BILL_DATE],
                ["Bill amount", h.MPOS_BILL_AMOUNT == null ? null : money(h.MPOS_BILL_AMOUNT)],
                ["Billed by", h.BILLED_BY],
                ["Shipping", money(h.SHIPPING_CHARGES)],
                ["COD charges", money(h.COD_CHARGES)],
                ["Gift wrap", money(h.GIFTWRAP_CHARGES)],
              ]}
            />
          </div>

          <h3>Items</h3>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th className="num">#</th>
                  <th>SKU</th>
                  <th className="num">MRP</th>
                  <th className="num">Discount</th>
                  <th className="num">Sale value</th>
                  <th className="num">GST</th>
                  <th className="num">Total</th>
                </tr>
              </thead>
              <tbody>
                {o.items.map((i) => {
                  const gst = Number(i.CGST_VALUE ?? 0) + Number(i.SGST_VALUE ?? 0) + Number(i.IGST_VALUE ?? 0);
                  return (
                    <tr key={String(i.ITEM_NO)}>
                      <td className="num">{text(i.ITEM_NO)}</td>
                      <td>{text(i.ITEM_SKU)}</td>
                      <td className="num">{money(i.MRP)}</td>
                      <td className="num">{money(i.DISCOUNT)}</td>
                      <td className="num">{money(i.SALE_VALUE)}</td>
                      <td className="num">{fmtMoney(gst)}</td>
                      <td className="num">{fmtMoney(Number(i.SALE_VALUE ?? 0) + gst)}</td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr className="totals-row">
                  <th scope="row" colSpan={6}>
                    Items total
                  </th>
                  <td className="num">{fmtMoney(itemsTotal)}</td>
                </tr>
              </tfoot>
            </table>
          </div>

          <h3>Status history</h3>
          {o.history.length === 0 ? (
            <div className="hint">No store action yet.</div>
          ) : (
            <ol className="ecom-history">
              {o.history.map((x, n) => (
                <li key={n}>
                  <StatusPill s={x.TO_STATUS} /> <span className="muted">{when(x.CHANGED_AT)}</span> · {x.CHANGED_BY}
                  {x.REMARKS && <div className="hint">{x.REMARKS}</div>}
                </li>
              ))}
            </ol>
          )}

          <h3>Received from vendor</h3>
          <div className="hint">
            {o.received.length === 0
              ? "—"
              : o.received.map((x) => (
                  <div key={x.LOAD_ID}>
                    {when(x.RECEIVED_AT)} · {x.PROCESS_STATUS}
                    {x.ERROR_MESSAGE ? ` · ${x.ERROR_MESSAGE}` : ""}
                  </div>
                ))}
          </div>
        </div>
      )}
    </dialog>
  );
}

const ACTION_LABEL: Record<EcomAction, string> = { ACCEPT: "Accept", REJECT: "Reject", BILL: "Enter MPOS bill", DELIVER: "Mark delivered" };
const ACTION_DONE: Record<EcomAction, string> = { ACCEPT: "accepted", REJECT: "rejected", BILL: "billed", DELIVER: "delivered" };

function ActionForm(props: {
  action: EcomAction;
  suggestedAmount: number;
  onCancel: () => void;
  onSubmit: (extra: { remarks?: string; bill_no?: string; bill_date?: string; bill_amount?: number }) => Promise<void>;
}) {
  const { action, suggestedAmount, onCancel, onSubmit } = props;
  const [remarks, setRemarks] = useState("");
  const [billNo, setBillNo] = useState("");
  const [billDate, setBillDate] = useState(today());
  const [amount, setAmount] = useState(suggestedAmount ? suggestedAmount.toFixed(2) : "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const bill = action === "BILL";
  const invalid =
    (action === "REJECT" && !remarks.trim()) || (bill && (!billNo.trim() || !billDate || !(Number(amount) >= 0) || amount === ""));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await onSubmit({
        remarks: remarks.trim() || undefined,
        ...(bill ? { bill_no: billNo.trim(), bill_date: billDate, bill_amount: Number(amount) } : {}),
      });
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="ecom-form" onSubmit={submit}>
      {bill && (
        <>
          <label>
            MPOS bill no
            <input value={billNo} onChange={(e) => setBillNo(e.target.value)} maxLength={50} autoFocus required />
          </label>
          <label>
            Bill date
            <input type="date" value={billDate} max={today()} onChange={(e) => setBillDate(e.target.value)} required />
          </label>
          <label>
            Bill amount (₹)
            <input type="number" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required />
          </label>
        </>
      )}
      <label className="grow">
        {action === "REJECT" ? "Reason (required)" : "Remarks (optional)"}
        <input value={remarks} onChange={(e) => setRemarks(e.target.value)} maxLength={500} autoFocus={!bill} />
      </label>
      <div className="ecom-form-actions">
        <button type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <button type="submit" className={action === "REJECT" ? "danger" : "primary"} disabled={busy || invalid}>
          {busy ? "Saving…" : `${ACTION_LABEL[action]} ✓`}
        </button>
      </div>
      {err && <div className="err">{err}</div>}
    </form>
  );
}

function Facts({ title, rows }: { title: string; rows: [string, unknown][] }) {
  return (
    <div className="ecom-facts">
      <h3>{title}</h3>
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{text(v)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
