import type { Market, Origin, Regime, Verdict } from "./types";

const nf = (o: Intl.NumberFormatOptions) => new Intl.NumberFormat("fr-FR", o);
const EUR = nf({ style: "currency", currency: "EUR" });
const EURS = nf({ style: "currency", currency: "EUR", signDisplay: "exceptZero" });
const PCT = nf({ style: "percent", minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: "exceptZero" });
const PCT0 = nf({ style: "percent", maximumFractionDigits: 1 });
let hidden = false;
export const setHidden = (v: boolean) => { hidden = v; };
export const NA = "n. d.";

export const eur = (x: number | null | undefined, signed = false) => x == null ? NA : hidden ? "•••• €" : (signed ? EURS : EUR).format(Math.abs(x) < 0.005 ? 0 : x);
export const pct = (x: number | null | undefined) => x == null ? NA : PCT.format(Math.abs(x) < 0.00005 ? 0 : x);
export const share = (x: number | null | undefined) => x == null ? NA : PCT0.format(x);
export const num = (x: number | null | undefined, d = 2) => x == null ? NA : nf({ maximumFractionDigits: d }).format(x);
/** Nombre de décimales adapté à l'ordre de grandeur : 45 140,58 mais 0,00002134. */
export function price(x: number | null | undefined, ccy?: string) {
  if (x == null) return NA;
  const a = Math.abs(x);
  const s = a >= 100 ? nf({ minimumFractionDigits: 2, maximumFractionDigits: 2 }) : a >= 1 ? nf({ minimumFractionDigits: 2, maximumFractionDigits: 4 }) : nf({ maximumSignificantDigits: 4 });
  return s.format(x) + (ccy ? " " + ({ USD: "$", EUR: "€", GBp: "pence", GBP: "£", JPY: "¥" }[ccy] ?? ccy) : "");
}
export const big = (x: number | null | undefined) => x == null ? NA : nf({ notation: "compact", maximumFractionDigits: 1 }).format(x) + " €";

const D = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short", year: "numeric" });
const DT = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const T = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const date = (s: string | null | undefined) => s ? D.format(new Date(s)) : NA;
export const dateTime = (s: string | null | undefined) => s ? DT.format(new Date(s)) : NA;
export const time = (s: string) => T.format(new Date(s));
export function duration(sec: number | null | undefined) {
  if (sec == null) return NA;
  if (sec < 90) return `${Math.round(sec)} s`;
  if (sec < 5400) return `${Math.round(sec / 60)} min`;
  if (sec < 172800) return `${Math.round(sec / 3600)} h`;
  return `${Math.round(sec / 86400)} jours`;
}
export const ago = (s: string | null | undefined) => s ? "il y a " + duration(Math.max(0, (Date.now() - +new Date(s)) / 1000)) : "jamais";

export const MARKETS: Record<Market, string> = { stock: "Actions", etf: "ETF", crypto: "Crypto", forex: "Forex", commodity: "Matières premières", index: "Indices" };
export const REGIMES: Record<Regime, string> = { bull: "Tendance haussière", bear: "Tendance baissière", range: "Sans tendance", stress: "Forte volatilité" };
export const VERDICTS: Record<Verdict, string> = { buy: "Achat", watch: "À surveiller", avoid: "À l'écart" };
export const ORIGINS: Record<Origin, string> = { manual: "Manuel", auto: "IA", stop_loss: "Stop Loss", take_profit: "Take Profit" };
export const PROVIDERS: Record<string, string> = { binance: "Binance", kraken: "Kraken", yahoo: "Yahoo Finance", frankfurter: "Taux de référence BCE" };
export const PARAMS: Record<string, string> = {
  channel: "Plus haut sur (bougies)", trend: "Tendance de fond (moyenne)", adx: "Force de tendance minimale (ADX)", stop_atr: "Stop (multiple de volatilité)", take_atr: "Objectif (multiple, 0 = aucun)",
  lookback: "Mesure de l'élan (bougies)", filter: "Moyenne de filtrage", strength: "Intensité minimale", rsi: "Période du RSI", oversold: "Seuil de survente", window: "Zone de cassure (bougies)",
  volume: "Volume minimal (× moyenne)", exit: "Moyenne de sortie", fast: "Moyenne rapide", slow: "Moyenne lente",
};
export const STRATS: Record<string, string> = { trend: "Suivi de tendance", momentum: "Momentum", reversion: "Retour à la moyenne", breakout: "Cassure", ma_cross: "Croisement de moyennes", "": "Aucune" };
