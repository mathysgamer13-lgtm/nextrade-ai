import type { Check } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string, public checks: Check[] = []) { super(message); }
  get waking() { return this.status === 0 || this.status === 502 || this.status === 503 && this.message === REVEIL; }
}
const REVEIL = "Le serveur ne répond pas encore";

/** Une instance gratuite endormie met jusqu'à une minute à repartir et peut répondre par une page d'attente. */
export async function api<T>(path: string, init?: { method?: string; body?: unknown; timeout?: number }): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api" + path, {
      method: init?.method ?? "GET",
      credentials: "same-origin",
      headers: { "X-Requested-With": "nextrade", ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
      signal: AbortSignal.timeout(init?.timeout ?? 45_000),
    });
  } catch {
    throw new ApiError(0, navigator.onLine ? REVEIL : "Pas de connexion Internet");
  }
  if (!r.headers.get("content-type")?.includes("json")) throw new ApiError(503, REVEIL);
  const d = await r.json();
  if (r.ok) return d as T;
  if (r.status === 401 && !path.startsWith("/auth")) window.dispatchEvent(new Event("nt:deconnecte"));
  const detail = d?.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) throw new ApiError(r.status, detail.message, detail.checks);
  if (Array.isArray(detail)) throw new ApiError(r.status, detail.map((x: { msg: string }) => x.msg.replace("Value error, ", "")).join(" ; "));
  throw new ApiError(r.status, detail ?? "Erreur inattendue");
}
export const post = <T,>(p: string, body: unknown = {}) => api<T>(p, { method: "POST", body });
export const put = <T,>(p: string, body: unknown = {}) => api<T>(p, { method: "PUT", body });
export const del = <T,>(p: string) => api<T>(p, { method: "DELETE", body: {} });
export const sym = encodeURIComponent;
