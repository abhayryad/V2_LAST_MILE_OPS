// Client for the V2 Dispatch store-portal API (ECOM PROJECT app/portal.py, /portal/api/*).
// Dev: vite.config.ts proxies /portal to the V2 Dispatch API on :8010.

export const ECOM_STATUSES = ["NEW", "ACCEPTED", "BILLED", "DELIVERED", "REJECTED"] as const;
export type EcomStatus = (typeof ECOM_STATUSES)[number];
export type EcomAction = "ACCEPT" | "REJECT" | "BILL" | "DELIVER";

/** Which actions each status allows (mirrors TRANSITIONS in app/portal.py). */
export const NEXT_ACTIONS: Record<EcomStatus, EcomAction[]> = {
  NEW: ["ACCEPT", "REJECT"],
  ACCEPTED: ["BILL", "REJECT"],
  BILLED: ["DELIVER"],
  DELIVERED: [],
  REJECTED: [],
};

export interface EcomInfo {
  env: string;
  schema: string;
  vendors: string[];
  billing_ready: boolean;
  envs: { env: string; schema: string }[];
}

export interface EcomStore {
  STORE_CODE: string;
  STORE_NAME: string | null;
  STORE_CITY: string | null;
  ORDERS: number;
  NEW_ORDERS: number;
}

export interface EcomOrderRow {
  SALES_ORDER_CODE: string;
  DISPLAY_ORDER_CODE: string | null;
  VENDOR_NAME: string;
  STORE_CODE: string | null;
  DISPLAY_ORDER_DATE: string | null;
  DISPLAY_ORDER_TIME: string | null;
  CUSTOMER_NAME: string | null;
  IS_COD: boolean | null;
  PAYMENT_INSTRUMENT: string | null;
  ORDER_STATUS: EcomStatus;
  CREATED_AT: string | null;
  UPDATED_AT: string | null;
  MPOS_BILL_NO: string | null;
  SHIP_TO_CITY: string | null;
  SHIP_TO_PINCODE: string | null;
  LINES: number | null;
  ORDER_VALUE: number | string | null;
}

type Row = Record<string, string | number | boolean | null>;

export interface EcomOrder {
  head: Row & { SALES_ORDER_CODE: string; ORDER_STATUS: EcomStatus };
  items: Row[];
  address: Row | null;
  history: { FROM_STATUS: string | null; TO_STATUS: string; REMARKS: string | null; CHANGED_BY: string; CHANGED_AT: string }[];
  received: { LOAD_ID: string; PROCESS_STATUS: string; ERROR_MESSAGE: string | null; RECEIVED_AT: string }[];
  billing_ready: boolean;
}

export interface ActionBody {
  action: EcomAction;
  staff: string;
  remarks?: string;
  bill_no?: string;
  bill_date?: string;
  bill_amount?: number;
}

export class EcomError extends Error {
  constructor(message: string, public status: number, public code?: string) {
    super(message);
  }
}

async function call<T>(method: string, url: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let r: Response;
  try {
    r = await fetch(url, {
      method,
      signal,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new EcomError("V2 Dispatch API is not reachable", 0);
  }
  if (!r.ok) {
    let msg = r.statusText || "request failed";
    let code: string | undefined;
    try {
      const j = await r.json();
      // V2 Dispatch errors: {status, error_code, message}; FastAPI validation: {detail}
      msg = j.message ?? (typeof j.detail === "string" ? j.detail : j.detail?.[0]?.msg) ?? msg;
      code = j.error_code;
    } catch {
      if (r.status === 502 || r.status === 504) msg = "V2 Dispatch API is not running";
    }
    throw new EcomError(msg, r.status, code);
  }
  return r.json() as Promise<T>;
}

const q = (p: Record<string, string | undefined>) =>
  new URLSearchParams(Object.entries(p).filter((e): e is [string, string] => !!e[1])).toString();

export const ecom = {
  info: (env: string, signal?: AbortSignal) => call<EcomInfo>("GET", `/portal/api/info?${q({ env })}`, undefined, signal),
  stores: (env: string, signal?: AbortSignal) => call<EcomStore[]>("GET", `/portal/api/stores?${q({ env })}`, undefined, signal),
  orders: (env: string, store: string, signal?: AbortSignal) =>
    call<EcomOrderRow[]>("GET", `/portal/api/orders?${q({ env, store })}`, undefined, signal),
  order: (env: string, code: string, signal?: AbortSignal) =>
    call<EcomOrder>("GET", `/portal/api/orders/${encodeURIComponent(code)}?${q({ env })}`, undefined, signal),
  act: (env: string, code: string, body: ActionBody) =>
    call<{ status: string; from_status: string }>(
      "POST", `/portal/api/orders/${encodeURIComponent(code)}/action?${q({ env })}`, body),
};
