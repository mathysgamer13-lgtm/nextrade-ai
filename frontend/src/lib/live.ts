import { useEffect, useMemo, useSyncExternalStore } from "react";
import type { Quote } from "./types";

/** Cours en direct reçus du serveur. La connexion se ferme en arrière-plan : rien ne dépend de l'iPhone. */
type Live = Pick<Quote, "price" | "change" | "as_of" | "received_at" | "provider" | "realtime">;
const quotes = new Map<string, Live>();
const subs = new Set<() => void>();
const watched = new Map<string, number>();
let ws: WebSocket | null = null, delay = 1000, timer = 0, wanted = false, state: "open" | "closed" = "closed";
const emit = () => subs.forEach((f) => f());

function connect() {
  if (!wanted || ws || document.hidden) return;
  const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`);
  ws = s;
  s.onopen = () => { delay = 1000; state = "open"; send(); emit(); };
  s.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "quote") { quotes.set(m.symbol, m); emit(); }
  };
  s.onclose = () => {
    if (ws === s) ws = null;
    state = "closed"; emit();
    clearTimeout(timer);
    timer = window.setTimeout(connect, delay);
    delay = Math.min(60_000, delay * 2);
  };
}
function send() { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: "watch", symbols: [...watched.keys()] })); }
document.addEventListener("visibilitychange", () => { if (document.hidden) ws?.close(); else { delay = 1000; clearTimeout(timer); connect(); } });

export function startLive() { wanted = true; connect(); }
export function stopLive() { wanted = false; ws?.close(); quotes.clear(); }

const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const useLiveState = () => useSyncExternalStore(subscribe, () => state);

/** Combine le cours de l'API et le flux direct ; le plus récent l'emporte. Le statut est recalculé avec l'heure actuelle. */
export function useQuote(symbol: string, base: Quote | null, provider: string): Quote | null {
  useEffect(() => {
    if (provider !== "binance") return;
    watched.set(symbol, (watched.get(symbol) ?? 0) + 1); send();
    return () => { const n = (watched.get(symbol) ?? 1) - 1; if (n) watched.set(symbol, n); else watched.delete(symbol); send(); };
  }, [symbol, provider]);
  const live = useSyncExternalStore(subscribe, () => quotes.get(symbol));
  return useMemo(() => {
    if (!live || (base && +new Date(base.as_of) >= +new Date(live.as_of))) return base;
    return { ...live, currency: base?.currency ?? "USDT", age_seconds: 0, status: Date.now() - +new Date(live.as_of) < 120_000 ? "live" : "stale" };
  }, [live, base]);
}
