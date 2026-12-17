import { useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import type { Act, Portfolio, Quote } from "./types";

/** Cours en direct reçus du serveur. La connexion se ferme en arrière-plan : rien ne dépend de l'iPhone. */
type Live = Pick<Quote, "price" | "change" | "as_of" | "received_at" | "provider" | "realtime">;
const quotes = new Map<string, Live>();
const subs = new Set<() => void>();
const watched = new Map<string, number>();
/** Actions du moteur, de la plus ancienne à la plus récente. Au-delà de 120, les premières sont oubliées. */
let acts: Act[] = [], serial = 0;
const hears = new Set<(a: Act, replay: boolean) => void>();
function hear(a: Act, replay: boolean) {
  const x = { ...a, k: ++serial };
  acts = [...acts.slice(-119), x];
  hears.forEach((f) => f(x, replay));
}
let ws: WebSocket | null = null, delay = 1000, timer = 0, wanted = false, state: "open" | "closed" = "closed";
const emit = () => subs.forEach((f) => f());

function connect() {
  if (!wanted || ws || document.hidden) return;
  const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`);
  ws = s;
  s.onopen = () => { delay = 1000; state = "open"; send(); s.send('{"type":"replay"}'); emit(); };
  s.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "quote") { quotes.set(m.symbol, m); emit(); }
    else if (m.type === "activity") { hear(m, false); emit(); }
    else if (m.type === "replay") { const last = acts.at(-1)?.at ?? ""; (m.items as Act[]).filter((a) => a.at > last).forEach((a) => hear(a, true)); emit(); }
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
export function stopLive() { wanted = false; ws?.close(); quotes.clear(); acts = []; }

const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const useLiveState = () => useSyncExternalStore(subscribe, () => state);

export const useActs = () => useSyncExternalStore(subscribe, () => acts);
/** Appelle `f` à chaque action du moteur. `replay` : action passée, renvoyée à l'ouverture de l'écran. */
export function useOnAct(f: (a: Act, replay: boolean) => void) {
  const ref = useRef(f);
  ref.current = f;
  useEffect(() => { const h = (a: Act, r: boolean) => ref.current(a, r); hears.add(h); return () => { hears.delete(h); }; }, []);
}

/** Portefeuille recalculé à chaque prix reçu en direct, avec le taux de change de la dernière valorisation du serveur. */
export function useLivePortfolio<T extends Portfolio>(p: T): T {
  const syms = p.positions.filter((x) => x.market === "crypto").map((x) => x.symbol).join();
  useEffect(() => {
    const l = syms ? syms.split(",") : [];
    l.forEach((s) => watched.set(s, (watched.get(s) ?? 0) + 1)); send();
    return () => { l.forEach((s) => { const n = (watched.get(s) ?? 1) - 1; if (n) watched.set(s, n); else watched.delete(s); }); send(); };
  }, [syms]);
  const key = useSyncExternalStore(subscribe, () => p.positions.map((x) => quotes.get(x.symbol)?.price ?? "").join());
  return useMemo(() => {
    let gain = 0;
    const positions = p.positions.map((x) => {
      const q = quotes.get(x.symbol);
      if (!q || x.market !== "crypto" || (x.quote && +new Date(q.as_of) <= +new Date(x.quote.as_of))) return x;
      const value = x.value * (q.price / x.price), d = value - x.value;
      gain += d;
      return { ...x, price: q.price, value, pnl: x.pnl + d, pnl_pct: (x.pnl + d) / x.cost };
    });
    if (!gain) return p;
    const equity = p.equity + gain;
    return { ...p, equity, exposure: p.exposure + gain, unrealized: p.unrealized + gain, day_change: p.day_change + gain, total_return: equity / p.initial - 1, positions: positions.map((x) => ({ ...x, weight: x.value / equity })) };
  }, [p, key]);
}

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
