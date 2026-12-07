/**
 * Dev-only mock of the MPOS Collection backend (/api/*), so every screen of the
 * frontend can be opened without SQL Server 28 or Snowflake.
 *
 *   npm run dev:mock      -> http://localhost:5174  (any username / password logs in)
 *
 * Shapes follow src/lib/api.ts. Data is invented; nothing is saved between restarts.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";

type Json = unknown;
type Handler = (ctx: { q: URLSearchParams; body: any; params: string[] }) => Json | Promise<Json>;

const STORES = [
  { code: "HD01", name: "V2 Retail - Lajpat Nagar", zone: "North", region: "Delhi NCR", state: "Delhi" },
  { code: "HD07", name: "V2 Retail - Ghaziabad", zone: "North", region: "Delhi NCR", state: "Uttar Pradesh" },
  { code: "HD22", name: "V2 Retail - Patna", zone: "East", region: "Bihar", state: "Bihar" },
  { code: "HD31", name: "V2 Retail - Ranchi", zone: "East", region: "Jharkhand", state: "Jharkhand" },
  { code: "HD45", name: "V2 Retail - Lucknow", zone: "North", region: "UP Central", state: "Uttar Pradesh" },
];
const MOP = ["CASH", "CARD", "PUPI", "CN"];
const KINDS = { M: "Mode of payment", S: "Sale", R: "Return", C: "Cancel" };
const ROLE_NAMES = { SALE_POSTING: "Sale Posting Download", REPORTS: "Reports", DEVICES: "mPOS Devices", ECOM: "E-com Orders" };

const iso = (d: Date) => d.toISOString().slice(0, 10);
const TODAY = iso(new Date());
const daysAgo = (n: number) => iso(new Date(Date.now() - n * 864e5));
const MIN_DATE = daysAgo(29);

/** Small deterministic random so numbers don't jump on every reload. */
function rnd(seed: string) {
  let h = 2166136261;
  for (const c of seed) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => ((h = Math.imul(h ^ (h >>> 15), 2246822507) ^ Math.imul(h ^ (h >>> 13), 3266489909)) >>> 0) / 2 ** 32;
}
const r2 = (n: number) => Math.round(n * 100) / 100;

function dates(start: string, end: string) {
  const out: string[] = [];
  for (let d = new Date(start); iso(d) <= end && out.length < 400; d = new Date(+d + 864e5)) out.push(iso(d));
  return out;
}
const pickStores = (store: string) => (store ? STORES.filter((s) => s.code === store) : STORES);

// ---------- users / session ----------

const now = () => new Date().toISOString();
function user(username: string, full_name: string, extra: Partial<Record<string, unknown>> = {}) {
  return {
    username, full_name, roles: ["SALE_POSTING", "REPORTS", "DEVICES", "ECOM"], locations: ["HO"],
    is_admin: false, is_builtin: false, is_active: true, must_change_password: false,
    created_at: daysAgo(20) + "T09:00:00", created_by: "admin", updated_at: null, updated_by: null,
    last_login_at: daysAgo(1) + "T10:15:00", ...extra,
  };
}
const users: any[] = [
  user("admin", "Administrator", { is_admin: true, is_builtin: true, created_by: null }),
  user("ravi", "Ravi Kumar", { roles: ["SALE_POSTING", "REPORTS"] }),
  user("hd22.approver", "Sunita Devi", { roles: ["DEVICES", "REPORTS"], locations: ["HD22"] }),
  user("priya", "Priya Sharma", { roles: ["REPORTS"], locations: ["HD01", "HD07"], is_active: false }),
  user("ho.admin", "Amit Verma", { is_admin: true }),
];
const activity: any[] = [];
let eventId = 1;
const log = (username: string | null, event: string, detail: string | null = null) =>
  activity.unshift({ id: eventId++, time: now(), username, actor: username, event, detail, ip: "127.0.0.1", user_agent: "mock" });
["LOGIN", "LOGIN_FAILED", "LOGOUT", "USER_CREATED", "PASSWORD_RESET"].forEach((e, i) =>
  log(users[i % users.length].username, e, e === "LOGIN_FAILED" ? "wrong password" : null));

let session: any = null; // one mock session for the whole dev server
const me = () => ({ ...session, role_names: ROLE_NAMES });

// ---------- dashboard / slips ----------

function dashboard(q: URLSearchParams) {
  const ds = dates(q.get("start") || MIN_DATE, q.get("end") || TODAY);
  const stores = pickStores(q.get("store") || "");
  const collection = ds.map((date) => {
    const row: Record<string, number | string> = { date };
    for (const c of MOP) row[c] = r2(stores.reduce((a, s) => a + rnd(date + s.code + c)() * (c === "CASH" ? 90000 : 40000), 0));
    return row;
  });
  const items = ds.map((date) => ({
    date,
    sold: stores.reduce((a, s) => a + Math.round(200 + rnd(date + s.code + "i")() * 400), 0),
    returned: stores.reduce((a, s) => a + Math.round(rnd(date + s.code + "r")() * 25), 0),
  }));
  const mop_totals = Object.fromEntries(MOP.map((c) => [c, r2(collection.reduce((a, r) => a + (r[c] as number), 0))]));
  const slips = ds.flatMap((date) =>
    stores.map((s) => {
      const f = rnd(date + s.code + "k")();
      return { store: s.code, date, downloadable: date !== TODAY, M: true, S: true, R: f > 0.3, C: f > 0.75 };
    }),
  ).reverse();
  return {
    codes: MOP,
    tiles: {
      collection: r2(Object.values(mop_totals).reduce((a, b) => a + b, 0)),
      bills: items.reduce((a, r) => a + Math.round(r.sold / 2.4), 0),
      items_sold: items.reduce((a, r) => a + r.sold, 0),
      items_returned: items.reduce((a, r) => a + r.returned, 0),
      cancelled: slips.filter((s) => s.C).length,
    },
    mop_totals, collection, items, today: TODAY, slips,
  };
}

function slipText(kind: string, store: string, date: string) {
  const g = rnd(kind + store + date);
  const head = `${kind}|${store}|${date.replaceAll("-", "")}|MPOS|V2RETAIL`;
  const lines = Array.from({ length: 12 }, (_, i) => {
    const amt = (100 + g() * 2500).toFixed(2);
    if (kind === "M") return `${MOP[i % MOP.length].padEnd(6)}|${String(i + 1).padStart(4, "0")}|${amt.padStart(10)}`;
    return `${store}T${(i % 3) + 1}|R${String(1000 + i)}|ART${String(Math.floor(g() * 9e5)).padStart(6, "0")}|${(1 + Math.floor(g() * 3))}|${amt.padStart(10)}`;
  });
  return [head, ...lines, `TOTAL|${lines.length}`].join("\r\n");
}

// ---------- reports ----------

const JOURNAL_COLS = ["STORE", "STORE_NAME", "BILL_DATE", "RECEIPT_NO", "TERMINAL", "SHIFT", "LINE_TYPE", "ARTICLE", "PRODUCT_NAME", "QTY", "AMOUNT", "MOP"];
function journalRows(q: URLSearchParams) {
  const stores = pickStores(q.get("store") || "");
  const ds = dates(q.get("start") || TODAY, q.get("end") || TODAY);
  const rows: (string | number)[][] = [];
  const products = ["Men Polo T-Shirt", "Ladies Kurti", "Kids Denim", "Bedsheet Double", "Sports Shoes", "Cotton Saree"];
  for (const d of ds) for (const s of stores) for (let i = 0; i < 40; i++) {
    const g = rnd(d + s.code + i);
    const pay = i % 4 === 3;
    rows.push([s.code, s.name, d, `${s.code}T1${String(5000 + i)}`, `${s.code}T${(i % 3) + 1}`, i < 20 ? "1" : "2",
      pay ? "PAYMENT" : "ITEM", pay ? "" : `ART${Math.floor(g() * 9e5)}`, pay ? "" : products[i % products.length],
      pay ? 0 : 1 + Math.floor(g() * 3), r2(199 + g() * 1800), pay ? MOP[i % MOP.length] : ""]);
  }
  return rows;
}

function perTerminal(q: URLSearchParams, kind: "dss" | "hc") {
  const store = q.get("store") || STORES[2].code;
  const date = q.get("date") || daysAgo(1);
  const terms = [`${store}T1`, `${store}T2`, `${store}T3`, `${store}R1`];
  const rows = terms.map((terminal, i) => {
    const g = rnd(store + date + terminal);
    const bills = Math.round(40 + g() * 120) * (terminal.includes("R") ? 0.1 : 1) | 0;
    const gross = r2(bills * (600 + g() * 900));
    const discount = r2(gross * 0.08);
    const net = r2(gross - discount);
    if (kind === "dss")
      return { store, date, terminal, bills, gross, discount, net, cn_count: i, cn_issue: r2(i * 450), cn_applied: r2(i * 300),
        cn_redeem: r2(i * 120), cash_refund: r2(i * 80), payable: r2(net - i * 300), rounded: r2(net - i * 300), net_sale: net };
    const cash = r2(net * 0.55), cn = r2(net * 0.05), pupi = r2(net - cash - cn);
    return { store, date, terminal, cashier: `E${10200 + i * 7}`, cash, cash_paid: 0, credit_note: cn, credit_note_paid: 0,
      pupi, pupi_paid: 0, net, net_paid: 0, diff: net, gross, discount, bills, avg_ticket: bills ? r2(net / bills) : 0 };
  });
  const keys = Object.keys(rows[0]).filter((k) => typeof (rows[0] as any)[k] === "number");
  const totals = Object.fromEntries(keys.map((k) => [k, r2(rows.reduce((a, r: any) => a + r[k], 0))]));
  const label: Record<string, string> = {
    store: "Store", date: "Date", terminal: "CTR.No", cashier: "Employee ID", bills: "No Of Bill", gross: "Gross Sale",
    discount: "Discount", net: kind === "dss" ? "NET Amount" : "Net Sale", cn_count: "No Of Credit Note Issue",
    cn_issue: "Credit Note Issue", cn_applied: "Credit Note Applied", cn_redeem: "Credit Note Redeem", cash_refund: "Cash Refund",
    payable: "Payable Amount", rounded: "Rounded Amt", net_sale: "Net Sale", cash: "Cash Sale", cash_paid: "Cash Paid",
    credit_note: "Credit Note", credit_note_paid: "Credit Note Paid", pupi: "PUPI", pupi_paid: "PUPI Paid",
    net_paid: "Net Sale Paid", diff: "Total Sale Diff", avg_ticket: "Average Ticket Size",
  };
  return { columns: Object.keys(rows[0]).map((key) => ({ key, label: label[key] ?? key })), rows, totals };
}

// ---------- devices ----------

const global = { enabled: true, reason: "", version: 1 };
const storeCfg: Record<string, any> = Object.fromEntries(STORES.map((s, i) => [s.code, {
  ho_enabled: i !== 4, ho_reason: i === 4 ? "Store audit this week" : "", day_control: i % 2 === 0, day_open: true,
  day_close_time: i % 2 === 0 ? "22:00" : null, approver: i === 2 ? "hd22.approver" : null, max_mpos: 6, version: 1,
}]));
const terminals: any[] = STORES.flatMap((s, si) =>
  Array.from({ length: [4, 3, 5, 2, 0][si] }, (_, i) => {
    const paired = i < 3 || si === 2;
    return {
      terminal_id: `${s.code}_MPOS_${i + 1}`, store: s.code, seq: i + 1,
      state: !paired ? "OFF" : i === 1 && si === 0 ? "DRAINING" : i === 2 && si === 1 ? "OFF" : "ON",
      reason: null, message: "", paired, bill_open: paired && i === 0, store_enabled: !(i === 2 && si === 1),
      veto: si === 2 && i === 4, veto_reason: si === 2 && i === 4 ? "Phone reported lost" : "",
      lock: false, lock_reason: "", phone: paired ? `Samsung A1${i} · ${s.code}` : null, app_version: paired ? "2.3.1" : null,
      paired_at: paired ? daysAgo(10 + i) + "T11:00:00" : null,
      last_seen: paired ? new Date(Date.now() - (si === 3 && i === 1 ? 9 : 0.3) * 6e4).toISOString() : null, version: 1,
    };
  }),
);
const devEvents: any[] = [];
let devEventId = 1;
const devLog = (level: string, target: string | null, event: string, oldV: string | null, newV: string | null, reason = "", affected = 1) =>
  devEvents.unshift({ id: devEventId++, time: now(), actor: session?.username ?? "admin", level, target, event, old: oldV, new: newV, reason, affected });
devLog("global", null, "GLOBAL_SWITCH", "OFF", "ON", "Rollout started", 14);
devLog("store", "HD45", "STORE_SWITCH", "ON", "OFF", "Store audit this week", 0);

const silent = (t: any) => t.paired && t.last_seen && Date.now() - +new Date(t.last_seen) > 120_000;
function counts(list: any[]) {
  return {
    terminals: list.length, on: list.filter((t) => t.state === "ON").length, draining: list.filter((t) => t.state === "DRAINING").length,
    off: list.filter((t) => t.state === "OFF").length, not_paired: list.filter((t) => !t.paired).length,
    bills_open: list.filter((t) => t.bill_open).length, silent: list.filter(silent).length,
  };
}
function deviceStore(code: string, withPhones = false) {
  const s = STORES.find((x) => x.code === code)!;
  const list = terminals.filter((t) => t.store === code);
  return {
    code, name: s.name, region: s.region, state: s.state, ...storeCfg[code], ...counts(list),
    ...(withPhones ? { phones: list.map((t) => ({ id: t.terminal_id, state: t.state, paired: t.paired, bill: t.bill_open, lock: t.lock, veto: t.veto, silent: silent(t), message: t.message })) } : {}),
  };
}
const term = (id: string) => {
  const t = terminals.find((x) => x.terminal_id === id);
  if (!t) throw new HttpError(404, `terminal ${id} not found`);
  return t;
};
const bump = (t: any) => ((t.version += 1), t);

class HttpError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

// ---------- routes ----------

const routes: [string, RegExp, Handler][] = [];
const on = (method: string, path: string, h: Handler) =>
  routes.push([method, new RegExp("^" + path.replace(/:[a-z]+/g, "([^/]+)") + "$"), h]);

on("GET", "/api/auth/me", () => { if (!session) throw new HttpError(401, "not logged in"); return me(); });
on("POST", "/api/auth/login", ({ body }) => {
  const name = String(body?.username || "").trim().toLowerCase();
  if (!name || !body?.password) throw new HttpError(401, "Wrong username or password");
  session = users.find((u) => u.username === name) ?? user(name, name, { is_admin: name === "admin" });
  if (!session.is_active) throw new HttpError(403, "This account is deactivated");
  session.last_login_at = now();
  log(name, "LOGIN");
  return me();
});
on("POST", "/api/auth/logout", () => { log(session?.username ?? null, "LOGOUT"); session = null; return { ok: true }; });
on("POST", "/api/auth/change-password", () => { session.must_change_password = false; log(session.username, "PASSWORD_CHANGED"); return me(); });

on("GET", "/api/admin/users", () => users);
on("POST", "/api/admin/users", ({ body }) => {
  if (users.some((u) => u.username === body.username)) throw new HttpError(409, "username already exists");
  const u = user(body.username, body.full_name, { roles: body.roles, locations: body.locations, is_admin: body.is_admin, must_change_password: body.must_change_password, last_login_at: null, created_at: now() });
  users.push(u); log(body.username, "USER_CREATED");
  return u;
});
on("PATCH", "/api/admin/users/:u", ({ params, body }) => {
  const u = users.find((x) => x.username === decodeURIComponent(params[0]));
  if (!u) throw new HttpError(404, "no such user");
  Object.assign(u, body, { updated_at: now(), updated_by: session?.username });
  log(u.username, "USER_UPDATED", JSON.stringify(body));
  return u;
});
on("POST", "/api/admin/users/:u/reset-password", ({ params, body }) => {
  const u = users.find((x) => x.username === decodeURIComponent(params[0]))!;
  u.must_change_password = !!body.must_change_password; log(u.username, "PASSWORD_RESET");
  return u;
});
on("GET", "/api/admin/defaults", () => ({ default_password: "Welcome@123" }));
on("GET", "/api/admin/stores", () => STORES);
on("GET", "/api/admin/activity", () => activity);

on("GET", "/api/meta", () => ({
  server: "mock (no database)", database: "datav2", stores: STORES.map((s) => s.code),
  min_date: MIN_DATE, max_date: TODAY, mop_codes: MOP, all_stores: true, kinds: KINDS,
}));
on("GET", "/api/data", ({ q }) => dashboard(q));

on("GET", "/api/reports/electronic-journal/summary", ({ q }) => {
  const rows = journalRows(q);
  return { lines: rows.length, item_lines: rows.filter((r) => r[6] === "ITEM").length, payment_lines: rows.filter((r) => r[6] === "PAYMENT").length,
    receipts: new Set(rows.map((r) => r[3] + "" + r[2])).size, stores: [...new Set(rows.map((r) => r[0] as string))] };
});
on("GET", "/api/reports/electronic-journal/rows", ({ q }) => {
  const page = +(q.get("page") || 1), size = +(q.get("size") || 100);
  return { columns: JOURNAL_COLS, text_columns: ["STORE", "RECEIPT_NO", "ARTICLE"], rows: journalRows(q).slice((page - 1) * size, page * size), page, size };
});
on("GET", "/api/reports/sale-by-hour", ({ q }) => {
  const rows = Array.from({ length: 12 }, (_, i) => {
    const g = rnd((q.get("store") || "") + q.get("date") + i);
    const transactions = Math.round(5 + g() * 45), amount = r2(transactions * (700 + g() * 600));
    return { hour: 10 + i, transactions, amount, avg: r2(amount / transactions) };
  });
  return { rows, totals: { transactions: rows.reduce((a, r) => a + r.transactions, 0), amount: r2(rows.reduce((a, r) => a + r.amount, 0)) } };
});
on("GET", "/api/reports/daily-sales-summary", ({ q }) => perTerminal(q, "dss"));
on("GET", "/api/reports/head-cashier", ({ q }) => perTerminal(q, "hc"));

on("GET", "/api/devices/overview", () => {
  const ho = !!session && (session.is_admin || session.locations.includes("HO"));
  const codes = ho ? STORES.map((s) => s.code) : session?.locations ?? [];
  return { is_ho: ho, loaded: true, global, totals: counts(terminals.filter((t) => codes.includes(t.store))), stores: codes.map((c: string) => deviceStore(c, true)) };
});
on("GET", "/api/devices/stores/:s", ({ params }) => ({
  ...deviceStore(params[0]), terminal_list: terminals.filter((t) => t.store === params[0]), global, can_change: true,
}));
on("GET", "/api/devices/history", ({ q }) => devEvents.filter((e) => !q.get("store_code") || !e.target || e.target.startsWith(q.get("store_code")!)).slice(0, 30));
on("POST", "/api/devices/terminals/:t/switch", ({ params, body }) => {
  const t = term(params[0]);
  t.store_enabled = body.on; t.state = body.on ? "ON" : t.bill_open ? "DRAINING" : "OFF"; t.reason = body.reason || null;
  devLog("terminal", t.terminal_id, "SWITCH", body.on ? "OFF" : "ON", body.on ? "ON" : "OFF", body.reason);
  return bump(t);
});
on("POST", "/api/devices/terminals/:t/pair-code", ({ params }) => {
  const code = String(100000 + Math.floor(Math.random() * 9e5));
  return { terminal_id: params[0], code, valid_minutes: 10, qr: { url: "http://localhost:5174/pair", terminal: params[0], code } };
});
on("POST", "/api/devices/terminals/:t/unpair", ({ params, body }) => {
  const t = term(params[0]); Object.assign(t, { paired: false, phone: null, app_version: null, paired_at: null, last_seen: null, state: "OFF" });
  devLog("terminal", t.terminal_id, "UNPAIR", "paired", "not paired", body.reason);
  return bump(t);
});
on("POST", "/api/devices/stores/:s/day", ({ params, body }) => {
  storeCfg[params[0]].day_open = body.open; storeCfg[params[0]].version++;
  devLog("store", params[0], body.open ? "DAY_OPEN" : "DAY_CLOSE", null, null);
  return { ...deviceStore(params[0]), terminal_list: terminals.filter((t) => t.store === params[0]), global, can_change: true };
});
on("POST", "/api/devices/stores/:s/settings", ({ params, body }) => {
  const { version: _v, ...rest } = body; Object.assign(storeCfg[params[0]], rest); storeCfg[params[0]].version++;
  devLog("store", params[0], "SETTINGS", null, JSON.stringify(rest));
  return { ...deviceStore(params[0]), terminal_list: terminals.filter((t) => t.store === params[0]), global, can_change: true };
});
on("POST", "/api/devices/preview", ({ body }) => {
  const list = body.level === "global" || !body.targets ? terminals
    : body.level === "stores" ? terminals.filter((t) => body.targets.includes(t.store)) : terminals.filter((t) => body.targets.includes(t.terminal_id));
  return { phones: list.filter((t) => t.paired).length, billing_now: list.filter((t) => t.bill_open).length, stores: new Set(list.map((t) => t.store)).size };
});
on("POST", "/api/devices/global", ({ body }) => {
  devLog("global", null, "GLOBAL_SWITCH", global.enabled ? "ON" : "OFF", body.on ? "ON" : "OFF", body.reason, terminals.length);
  Object.assign(global, { enabled: body.on, reason: body.reason, version: global.version + 1 });
  return global;
});
on("POST", "/api/devices/stores/switch", ({ body }) => {
  const codes: string[] = body.stores ?? STORES.map((s) => s.code);
  codes.forEach((c) => { Object.assign(storeCfg[c], { ho_enabled: body.on, ho_reason: body.reason }); storeCfg[c].version++; devLog("store", c, "STORE_SWITCH", null, body.on ? "ON" : "OFF", body.reason); });
  return { stores_changed: codes.length };
});
on("POST", "/api/devices/add", ({ body }) => {
  const added: string[] = [], at_limit: string[] = [];
  for (const c of body.stores ?? STORES.map((s) => s.code)) for (let i = 0; i < body.count; i++) {
    const list = terminals.filter((t) => t.store === c);
    if (list.length >= storeCfg[c].max_mpos) { at_limit.push(c); break; }
    const id = `${c}_MPOS_${list.length + 1}`;
    terminals.push({ ...term(terminals[0].terminal_id), terminal_id: id, store: c, seq: list.length + 1, paired: false, state: "OFF", bill_open: false, phone: null, app_version: null, paired_at: null, last_seen: null, veto: false, veto_reason: "", version: 1 });
    added.push(id);
  }
  return { added, at_limit: [...new Set(at_limit)] };
});
for (const kind of ["veto", "lock"] as const)
  on("POST", `/api/devices/terminals/:t/${kind}`, ({ params, body }) => {
    const t = term(params[0]); t[kind] = body.active; t[`${kind}_reason`] = body.active ? body.reason : "";
    devLog("terminal", t.terminal_id, kind.toUpperCase(), String(!body.active), String(body.active), body.reason);
    return bump(t);
  });
on("POST", "/api/devices/terminals/:t/retire", ({ params, body }) => {
  terminals.splice(terminals.indexOf(term(params[0])), 1); devLog("terminal", params[0], "RETIRE", null, null, body.reason);
  return { retired: params[0] };
});

// ---------- e-com orders (V2 Dispatch store portal, /portal/api/*) ----------

const ECOM_TRANSITIONS: Record<string, [string[], string]> = {
  ACCEPT: [["NEW"], "ACCEPTED"], REJECT: [["NEW", "ACCEPTED"], "REJECTED"], BILL: [["ACCEPTED"], "BILLED"], DELIVER: [["BILLED"], "DELIVERED"],
};
const CUSTOMERS = ["Anjali Singh", "Rahul Gupta", "Meena Kumari", "Vikas Yadav", "Pooja Mishra", "Arjun Rao", "Neha Jha", "Sanjay Paswan"];
const CITIES: Record<string, [string, string, string]> = {
  HD01: ["New Delhi", "Delhi", "110024"], HD07: ["Ghaziabad", "Uttar Pradesh", "201001"], HD22: ["Patna", "Bihar", "800001"],
  HD31: ["Ranchi", "Jharkhand", "834001"], HD45: ["Lucknow", "Uttar Pradesh", "226001"],
};
const ecomOrders = Array.from({ length: 24 }, (_, n) => {
  const g = rnd("ecom" + n);
  const store = STORES[n % STORES.length];
  const vendor = n % 3 === 0 ? "GH" : "UT";
  const status = ["NEW", "NEW", "ACCEPTED", "BILLED", "DELIVERED", "NEW", "ACCEPTED", "REJECTED"][n % 8];
  const date = daysAgo(Math.floor(n / 5));
  const [city, state, pin] = CITIES[store.code];
  const items = Array.from({ length: 1 + Math.floor(g() * 3) }, (_, i) => {
    const mrp = r2(299 + Math.floor(g() * 15) * 100), discount = r2(mrp * 0.1), sale = r2(mrp - discount), gst = r2(sale * 0.025);
    return { SALES_ORDER_CODE: "", ITEM_NO: i + 1, ITEM_SKU: `SKU${100200 + n * 7 + i}`, ST_CD: store.code, MRP: mrp, DISCOUNT: discount,
      SALE_VALUE: sale, SHIPPING_CHARGES: 0, CGST_RATE: 2.5, SGST_RATE: 2.5, IGST_RATE: 0, CGST_VALUE: gst, SGST_VALUE: gst, IGST_VALUE: 0 };
  });
  const code = `${vendor}-${260000 + n * 13}`;
  items.forEach((i) => (i.SALES_ORDER_CODE = code));
  const value = r2(items.reduce((a, i) => a + i.SALE_VALUE + i.CGST_VALUE + i.SGST_VALUE, 0));
  const cod = g() > 0.55;
  const created = `${date}T${String(9 + (n % 10)).padStart(2, "0")}:${String((n * 7) % 60).padStart(2, "0")}:00`;
  const history: any[] = [];
  const step = (from: string | null, to: string, remarks: string | null) =>
    history.push({ FROM_STATUS: from, TO_STATUS: to, REMARKS: remarks, CHANGED_BY: "Ravi Kumar", CHANGED_AT: created.replace("T0", "T1"), ST_CD: store.code });
  if (["ACCEPTED", "BILLED", "DELIVERED"].includes(status)) step("NEW", "ACCEPTED", null);
  if (["BILLED", "DELIVERED"].includes(status)) step("ACCEPTED", "BILLED", `MPOS bill ${store.code}B${4100 + n}, Rs ${value}`);
  if (status === "DELIVERED") step("BILLED", "DELIVERED", "Handed to courier");
  if (status === "REJECTED") step("NEW", "REJECTED", "Item out of stock");
  const billed = ["BILLED", "DELIVERED"].includes(status);
  return {
    head: {
      SALES_ORDER_CODE: code, DISPLAY_ORDER_CODE: `${vendor}${88000 + n}`, VENDOR_NAME: vendor, ST_CD: store.code, ASSIGNED_STORE: null,
      STORE_CODE: store.code, STORE_NAME: store.name, DISPLAY_ORDER_DATE: date, DISPLAY_ORDER_TIME: created.slice(11),
      CUSTOMER_CODE: `C${50000 + n}`, CUSTOMER_NAME: CUSTOMERS[n % CUSTOMERS.length], CHANNEL: vendor === "GH" ? "APP" : "WEB",
      NOTIFICATION_EMAIL: `customer${n}@example.com`, IS_COD: cod, PAYMENT_INSTRUMENT: cod ? "COD" : "PREPAID",
      SHIPPING_CHARGES: value < 999 ? 49 : 0, GIFTWRAP_CHARGES: 0, COD_CHARGES: cod ? 30 : 0, PICK_FROM_STORE: store.code,
      ORDER_STATUS: status, STATUS_UPDATED_AT: created, STORE_REMARKS: null, CREATED_AT: created, UPDATED_AT: created,
      MPOS_BILL_NO: billed ? `${store.code}B${4100 + n}` : null, MPOS_BILL_DATE: billed ? date : null,
      MPOS_BILL_AMOUNT: billed ? value : null, BILLED_BY: billed ? "Ravi Kumar" : null,
    } as Record<string, any>,
    items,
    address: {
      SALES_ORDER_CODE: code, SHIP_TO_NAME: CUSTOMERS[n % CUSTOMERS.length], SHIP_TO_ADDRESSLINE: `${10 + n}, Sector ${1 + (n % 9)}`,
      SHIP_TO_CITY: city, SHIP_TO_STATE: state, SHIP_TO_PINCODE: pin, SHIP_TO_PHONE: `98${String(10000000 + n * 7919).slice(0, 8)}`,
    },
    history,
    received: [{ LOAD_ID: `mock-load-${n}`, PROCESS_STATUS: "LOADED", ERROR_MESSAGE: null, RECEIVED_AT: created }],
    value,
  };
}).sort((a, b) => (a.head.CREATED_AT < b.head.CREATED_AT ? 1 : -1)); // newest first, like the real query

function ecomRow(o: (typeof ecomOrders)[number]) {
  const h = o.head;
  return {
    SALES_ORDER_CODE: h.SALES_ORDER_CODE, DISPLAY_ORDER_CODE: h.DISPLAY_ORDER_CODE, VENDOR_NAME: h.VENDOR_NAME, STORE_CODE: h.STORE_CODE,
    DISPLAY_ORDER_DATE: h.DISPLAY_ORDER_DATE, DISPLAY_ORDER_TIME: h.DISPLAY_ORDER_TIME, CUSTOMER_NAME: h.CUSTOMER_NAME, IS_COD: h.IS_COD,
    PAYMENT_INSTRUMENT: h.PAYMENT_INSTRUMENT, ORDER_STATUS: h.ORDER_STATUS, CREATED_AT: h.CREATED_AT, UPDATED_AT: h.UPDATED_AT,
    MPOS_BILL_NO: h.MPOS_BILL_NO, SHIP_TO_CITY: o.address.SHIP_TO_CITY, SHIP_TO_PINCODE: o.address.SHIP_TO_PINCODE,
    LINES: o.items.length, ORDER_VALUE: o.value,
  };
}

/** Same replies (and error shape {status, error_code, message}) as app/portal.py. */
async function ecomMock(req: IncomingMessage, res: ServerResponse, url: URL) {
  const fail = (status: number, error_code: string, message: string) =>
    send(res, status, JSON.stringify({ status: "ERROR", error_code, message }));
  const env = url.searchParams.get("env") || "dev";
  if (!["dev", "test"].includes(env)) return fail(400, "UNKNOWN_ENV", "portal is only open for: dev, test");
  const path = url.pathname.slice("/portal/api".length);
  const ok = (body: unknown) => send(res, 200, JSON.stringify(body));

  if (path === "/info")
    return ok({ env, schema: env === "test" ? "ECOM_TEST" : "dbo", vendors: ["GH", "UT"], billing_ready: true,
      envs: [{ env: "dev", schema: "dbo" }, { env: "test", schema: "ECOM_TEST" }] });
  if (path === "/stores")
    return ok(STORES.map((s) => {
      const mine = ecomOrders.filter((o) => o.head.STORE_CODE === s.code);
      return { STORE_CODE: s.code, STORE_NAME: s.name, STORE_CITY: s.state, ORDERS: mine.length,
        NEW_ORDERS: mine.filter((o) => o.head.ORDER_STATUS === "NEW").length };
    }));
  if (path === "/orders" && req.method === "GET") {
    const store = url.searchParams.get("store"), status = url.searchParams.get("status");
    return ok(ecomOrders.filter((o) => (!store || o.head.STORE_CODE === store) && (!status || o.head.ORDER_STATUS === status)).map(ecomRow));
  }
  const m = path.match(/^\/orders\/([^/]+)(\/action)?$/);
  const o = m && ecomOrders.find((x) => x.head.SALES_ORDER_CODE === decodeURIComponent(m[1]));
  if (!m) return fail(404, "NOT_FOUND", "no such endpoint in the mock");
  if (!o) return fail(404, "NOT_FOUND", `order ${decodeURIComponent(m[1])} not found`);
  if (!m[2]) {
    const { value: _v, ...detail } = o;
    return ok({ ...detail, billing_ready: true });
  }
  const act = (await readBody(req)) ?? {};
  const rule = ECOM_TRANSITIONS[act.action];
  if (!rule || !act.staff) return fail(422, "VALIDATION_FAILED", "action and staff are required");
  const [from, to] = rule;
  const current = o.head.ORDER_STATUS;
  if (!from.includes(current)) return fail(409, "WRONG_STATUS", `order is ${current}; ${act.action.toLowerCase()} needs ${from.join(" or ")}`);
  if (act.action === "REJECT" && !act.remarks) return fail(422, "VALIDATION_FAILED", "a reason is required to reject an order");
  let note = act.remarks ?? null;
  if (act.action === "BILL") {
    if (!act.bill_no || !act.bill_date || act.bill_amount == null) return fail(422, "VALIDATION_FAILED", "MPOS bill needs: bill_no, bill_date, bill_amount");
    const other = ecomOrders.find((x) => x !== o && x.head.MPOS_BILL_NO === act.bill_no && x.head.STORE_CODE === o.head.STORE_CODE);
    if (other) return fail(409, "BILL_NO_USED", `bill ${act.bill_no} is already used for order ${other.head.SALES_ORDER_CODE}`);
    Object.assign(o.head, { MPOS_BILL_NO: act.bill_no, MPOS_BILL_DATE: act.bill_date, MPOS_BILL_AMOUNT: act.bill_amount, BILLED_BY: act.staff });
    note = `MPOS bill ${act.bill_no}, Rs ${act.bill_amount}` + (act.remarks ? ` - ${act.remarks}` : "");
  }
  Object.assign(o.head, { ORDER_STATUS: to, UPDATED_AT: now(), STATUS_UPDATED_AT: now() });
  o.history.push({ FROM_STATUS: current, TO_STATUS: to, REMARKS: note, CHANGED_BY: act.staff, CHANGED_AT: now(), ST_CD: o.head.STORE_CODE });
  return ok({ status: "SUCCESS", sales_order_code: o.head.SALES_ORDER_CODE, from_status: current });
}

// ---------- plugin ----------

function send(res: ServerResponse, status: number, body: string, type = "application/json", extra: Record<string, string> = {}) {
  res.writeHead(status, { "Content-Type": type, ...extra });
  res.end(body);
}

async function readBody(req: IncomingMessage) {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  try { return raw ? JSON.parse(raw) : undefined; } catch { return undefined; }
}

export function mockApi(): Plugin {
  return {
    name: "mpos-mock-api",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const url = new URL(req.url ?? "/", "http://x");
        if (url.pathname.startsWith("/portal/api/")) return ecomMock(req, res, url);
        if (!url.pathname.startsWith("/api/")) return next();
        const method = req.method ?? "GET";
        try {
          // files: slip text, Excel and ZIP downloads
          const slip = url.pathname.match(/^\/api\/slip\/([MSRC])\/([^/]+)\/([^/]+)$/);
          if (slip) {
            const [, k, s, d] = slip.map(decodeURIComponent);
            const dl = url.searchParams.get("download") ? { "Content-Disposition": `attachment; filename="${k}_${s}_${d}.txt"` } : {};
            return send(res, 200, slipText(k, s, d), "text/plain; charset=utf-8", dl);
          }
          if (/\.(xlsx|zip)$/.test(url.pathname))
            return send(res, 200, "Mock mode: downloads are not generated without the real backend.\r\n", "text/plain",
              { "Content-Disposition": `attachment; filename="mock-${url.pathname.split("/").pop()}.txt"` });

          for (const [m, re, h] of routes) {
            const hit = m === method && url.pathname.match(re);
            if (!hit) continue;
            if (!session && !url.pathname.startsWith("/api/auth/")) throw new HttpError(401, "not logged in");
            const body = method === "GET" ? undefined : await readBody(req);
            return send(res, 200, JSON.stringify(await h({ q: url.searchParams, body, params: hit.slice(1).map(decodeURIComponent) })));
          }
          throw new HttpError(404, `mock has no ${method} ${url.pathname}`);
        } catch (e) {
          const status = e instanceof HttpError ? e.status : 500;
          send(res, status, JSON.stringify({ detail: (e as Error).message }));
        }
      });
    },
  };
}
