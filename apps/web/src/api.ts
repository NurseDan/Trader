export type RecordValue = Record<string, unknown>;
export interface Snapshot extends RecordValue {
  execution_mode: string;
  data_mode: string;
  state_version: number;
  now: string;
  equity?: string;
  cash: RecordValue;
  positions: Record<string, number>;
  orders: RecordValue[];
  gate: RecordValue;
  replay: RecordValue;
  service: RecordValue;
  provenance: RecordValue;
}

export const asRecord = (value: unknown): RecordValue => value && typeof value === "object" && !Array.isArray(value) ? value as RecordValue : {};
export const asArray = (value: unknown): RecordValue[] => Array.isArray(value) ? value.map(asRecord) : [];
export const stringValue = (value: unknown, fallback = "") => value === null || value === undefined ? fallback : String(value);

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 7000);
  try {
    const response = await fetch(path, { ...options, signal: controller.signal, cache: "no-store", credentials: "same-origin" });
    const body = await response.json();
    if (!response.ok) throw new Error(stringValue(body.detail ?? body.message ?? body.code, `Request failed (${response.status})`));
    return body as T;
  } finally { window.clearTimeout(timeout); }
}

export function takeFragmentToken(): string {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const token = params.get("token") ?? "";
  if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
  return token.length >= 32 ? token : "";
}
