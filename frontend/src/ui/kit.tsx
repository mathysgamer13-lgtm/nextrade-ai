import { CircleAlert, RefreshCw, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";
import { Link } from "react-router";
import { ApiError } from "../lib/api";
import { PROVIDERS, VERDICTS, duration, pct, price, time } from "../lib/format";
import { useQuote } from "../lib/live";
import type { Asset, Check, Quote, Verdict } from "../lib/types";
import { Flash, moving } from "./motion";

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");
export const tone = (x: number | null | undefined) => !x || Math.abs(x) < 1e-9 ? "text-papier" : x > 0 ? "text-emeraude" : "text-corail";

/** Titre dont les lettres montent une à une. */
export function Titre({ children: text, className }: { children: string; className?: string }) {
  let i = 0;
  return <h1 key={text} className={className}><span className="sr-only">{text}</span><span aria-hidden>{text.split(" ").map((w, k) => <span key={k} className="inline-block whitespace-nowrap">{[...w].map((c) => <span key={i} className="lettre" style={{ "--i": i++ } as React.CSSProperties}><span>{c}</span></span>)}{k < text.split(" ").length - 1 && <span className="whitespace-pre"> </span>}</span>)}</span></h1>;
}
/** `scene` : dessin propre à l'écran, derrière son titre. */
export function Page({ title, aside, scene, children }: { title: string; aside?: ReactNode; scene?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = `${title} · NEXTRADE AI`; }, [title]);
  return (
    <div className="relative mx-auto max-w-6xl px-5 pb-12 pt-5 lg:px-8 lg:pt-8">
      <header className={cx("relative mb-6", scene ? "-mx-5 -mt-5 h-64 lg:-mx-8 lg:-mt-8 lg:h-80" : "")}>
        {scene && <div className="absolute inset-0 [mask-image:linear-gradient(#000_72%,transparent)]">{scene}</div>}
        <div className={cx("pointer-events-none flex items-end justify-between gap-4", !!scene && "absolute inset-x-5 bottom-0 lg:inset-x-8")}><Titre>{title}</Titre><div className="pointer-events-auto shrink-0">{aside}</div></div>
      </header>
      {children}
    </div>
  );
}
export function Section({ title, aside, children, className }: { title?: string; aside?: ReactNode; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLElement>(null), [seen, setSeen] = useState(() => !moving());
  useEffect(() => {
    if (seen) return;
    const o = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setSeen(true); o.disconnect(); } }, { rootMargin: "0px 0px -6% 0px" });
    o.observe(ref.current!);
    return () => o.disconnect();
  }, []);
  return (
    <section ref={ref} data-vu={seen ? 1 : 0} className={cx("section mb-10", className)}>
      {title && <><div className="flex min-h-12 items-center justify-between gap-3"><h2>{title}</h2>{aside}</div><div className="trait mb-1" /></>}
      {children}
    </section>
  );
}
export function Stat({ label, children, tone: t }: { label: string; children: ReactNode; tone?: string }) {
  return <div className="min-w-0"><dt className="text-[13px] text-brume">{label}</dt><dd className={cx("chiffre text-[19px] font-medium leading-tight", t)}>{children}</dd></div>;
}
export const Stats = ({ children, className }: { children: ReactNode; className?: string }) => <dl className={cx("grid grid-cols-2 gap-x-6 gap-y-4 py-3 sm:grid-cols-3 lg:grid-cols-4", className)}>{children}</dl>;

const KIND = {
  main: "nacre reflet text-nuit font-semibold", quiet: "verre text-papier active:bg-relief", danger: "bg-corail reflet text-nuit font-semibold",
  text: "text-perle px-0!", outline: "border border-ligne text-papier active:bg-relief",
};
export function Button({ kind = "quiet", busy, className, children, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: keyof typeof KIND; busy?: boolean }) {
  return (
    <button type="button" {...p} disabled={p.disabled || busy} aria-busy={busy} className={cx("inline-flex min-h-11 items-center justify-center gap-2 rounded-full px-5 transition-transform duration-200 active:scale-[.96] disabled:opacity-45", KIND[kind], className)}>
      {busy && <RefreshCw size={16} className="animate-spin" aria-hidden />}{children}
    </button>
  );
}
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [thumb, setThumb] = useState<{ x: number; w: number } | null>(null);
  const n = options.length;
  useLayoutEffect(() => {
    const measure = () => { const b = box.current?.querySelector<HTMLElement>("[aria-pressed=true]"); setThumb(b ? { x: b.offsetLeft, w: b.offsetWidth } : null); };
    measure();
    const o = new ResizeObserver(measure); o.observe(box.current!);
    return () => o.disconnect();
  }, [value, n]);
  return (
    <div ref={box} role="group" aria-label={label} className="relative -mx-5 flex gap-1 overflow-x-auto px-5 py-1 [scrollbar-width:none] lg:mx-0 lg:px-0">
      {thumb && <span aria-hidden className="absolute left-0 top-1 h-11 rounded-full bg-papier transition-[transform,width] duration-500 ease-vif" style={{ width: thumb.w, transform: `translateX(${thumb.x}px)` }} />}
      {options.map(([v, l]) => (
        <button key={v} type="button" aria-pressed={v === value} onClick={(e) => { e.currentTarget.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" }); onChange(v); }}
          className={cx("relative min-h-11 shrink-0 rounded-full px-4 text-[14px] transition-colors duration-300", v === value ? "font-semibold text-nuit" : "text-brume")}>{l}</button>
      ))}
    </div>
  );
}
export function Toggle({ checked, onChange, label, detail, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; detail?: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)} className="filet flex min-h-13 w-full items-center justify-between gap-4 border-b py-2.5 text-left disabled:opacity-50">
      <span><span className="block">{label}</span>{detail && <span className="block text-[13px] text-brume">{detail}</span>}</span>
      <span className={cx("relative h-7 w-12 shrink-0 rounded-full transition-colors duration-500", checked ? "nacre" : "bg-ligne")}><span className={cx("absolute top-0.5 size-6 left-0.5 rounded-full shadow-md transition-all duration-400 ease-rebond", checked ? "translate-x-5 bg-nuit" : "bg-papier")} /></span>
    </button>
  );
}
export function Field({ label, hint, error, suffix, ...p }: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: ReactNode; error?: string | null; suffix?: string }) {
  const id = useId();
  return (
    <div className="mb-4">
      <label htmlFor={id} className="mb-1.5 block text-[14px] text-brume">{label}</label>
      <div className={cx("flex items-center rounded-2xl border bg-encre transition-colors focus-within:border-perle", error ? "border-corail" : "border-ligne")}>
        <input id={id} aria-describedby={id + "d"} aria-invalid={!!error} {...p} className="chiffre min-h-12 w-full bg-transparent px-3.5 outline-none" />
        {suffix && <span className="pr-3.5 text-brume">{suffix}</span>}
      </div>
      <div id={id + "d"} className={cx("mt-1 text-[13px]", error ? "text-corail" : "text-brume")}>{error ?? hint}</div>
    </div>
  );
}
export function Select({ label, children, ...p }: React.SelectHTMLAttributes<HTMLSelectElement> & { label: string }) {
  const id = useId();
  return <div className="mb-4"><label htmlFor={id} className="mb-1.5 block text-[14px] text-brume">{label}</label>
    <select id={id} {...p} className="min-h-12 w-full rounded-2xl border border-ligne bg-encre px-3.5">{children}</select></div>;
}

export const Skeleton = ({ rows = 5, h = "h-13" }: { rows?: number; h?: string }) => <div aria-label="Chargement" role="status">{Array.from({ length: rows }, (_, i) => <div key={i} className={cx("attente mb-2 rounded-2xl", h)} />)}</div>;
export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="max-w-prose py-6 text-brume">{children}{action && <div className="mt-4">{action}</div>}</div>;
}
export function Notice({ kind = "info", children, action }: { kind?: "info" | "warn" | "bad"; children: ReactNode; action?: ReactNode }) {
  const c = { info: "border-ligne bg-encre", warn: "border-ambre/50 bg-ambre/8", bad: "border-corail/50 bg-corail/8" }[kind];
  return (
    <div role={kind === "bad" ? "alert" : undefined} className={cx("mb-4 flex items-start gap-3 rounded-2xl border p-4 text-[14px]", c)}>
      {kind !== "info" && <CircleAlert size={18} className={cx("mt-0.5 shrink-0", kind === "bad" ? "text-corail" : "text-ambre")} aria-hidden />}
      <div className="min-w-0 flex-1">{children}</div>{action}
    </div>
  );
}
export function Failure({ error, retry }: { error: unknown; retry?: () => void }) {
  const e = error as ApiError;
  return <Notice kind="bad" action={retry && <button type="button" className="shrink-0 text-perle" onClick={retry}>Réessayer</button>}>{e.message}</Notice>;
}
/** Affiche chargement, erreur ou contenu ; conserve les données affichées si une actualisation échoue, en le signalant. */
export function Query<T>({ q, children, rows }: { q: { data?: T; error: unknown; refetch: () => unknown }; children: (d: T) => ReactNode; rows?: number }) {
  if (q.data !== undefined) return <>{q.error != null && <Notice kind="warn">Actualisation impossible : {(q.error as Error).message}. Les données affichées peuvent être dépassées.</Notice>}{children(q.data)}</>;
  if (q.error) return <Failure error={q.error} retry={() => q.refetch()} />;
  return <Skeleton rows={rows} />;
}

export function QuoteStatus({ q, long }: { q: Quote | null; long?: boolean }) {
  if (!q) return <span className="text-brume">Aucun prix reçu</span>;
  const age = Math.max(0, (Date.now() - +new Date(q.as_of)) / 1000);
  const label = q.status === "live" ? "En direct" : q.status === "delayed" ? `Différé de ${duration(age)}` : q.status === "closed" ? "Marché fermé" : `Ancien : ${duration(age)}`;
  const c = q.status === "live" ? "text-emeraude" : q.status === "stale" ? "text-ambre" : "text-brume";
  return <span className={c}>{label}{long && <span className="text-brume">, {q.status === "live" ? time(q.as_of) : new Date(q.as_of).toLocaleString("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}, {PROVIDERS[q.provider] ?? q.provider}</span>}</span>;
}
const VC: Record<Verdict, string> = { buy: "text-emeraude", watch: "text-ambre", avoid: "text-brume" };
export const VerdictText = ({ v }: { v: Verdict }) => <span className={VC[v]}>{VERDICTS[v]}</span>;

export function AssetRow({ a, showScore }: { a: Asset; showScore?: boolean }) {
  const q = useQuote(a.symbol, a.quote, a.provider);
  return (
    <Link to={`/actif/${encodeURIComponent(a.symbol)}`} className="filet flex min-h-15 items-center gap-3 border-b py-2.5 transition-colors active:bg-encre">
      {showScore && <span className={cx("titre w-9 shrink-0 text-[25px] font-medium", a.analysis ? VC[a.analysis.verdict] : "text-ligne")} aria-label={a.analysis ? `Score ${a.analysis.score}` : "Pas encore analysé"}>{a.analysis ? Math.round(a.analysis.score) : "–"}</span>}
      <span className="min-w-0 flex-1"><span className="block truncate">{a.name}</span>
        <span className="block truncate text-[13px] text-brume">{a.symbol}{showScore && a.analysis ? <>, <VerdictText v={a.analysis.verdict} /></> : <>, <QuoteStatus q={q} /></>}</span></span>
      <span className="chiffre shrink-0 text-right"><Flash value={q?.price} className="block">{q ? price(q.price, q.currency) : <span className="text-brume">Pas de prix</span>}</Flash>
        <span className={cx("block text-[14px]", tone(q?.change))}>{q?.change != null ? pct(q.change) : ""}</span></span>
    </Link>
  );
}
export function Checks({ items, all }: { items: Check[]; all?: boolean }) {
  const rows = all ? items : items.filter((c) => !c.ok);
  return <ul>{rows.map((c) => <li key={c.name} className="filet flex gap-3 border-b py-2 text-[14px]"><span className={cx("w-14 shrink-0 font-medium", c.ok ? "text-emeraude" : "text-corail")}>{c.ok ? "Validé" : "Refusé"}</span><span><span className="block">{c.name}</span><span className="text-brume">{c.detail}</span></span></li>)}</ul>;
}

export function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const from = useRef<{ y: number; t: number } | null>(null);
  useEffect(() => { const d = ref.current!; d.showModal(); document.body.style.overflow = "hidden"; return () => { document.body.style.overflow = ""; d.close(); }; }, []);
  /** Referme en accompagnant le geste, puis prévient l'écran. */
  const leave = () => {
    const d = ref.current!;
    if (!moving() || innerWidth >= 640) return onClose();
    d.animate([{ transform: d.style.transform || "none" }, { transform: "translateY(100%)" }], { duration: 200, easing: "ease-in", fill: "forwards" }).onfinish = onClose;
  };
  const pull = {
    onPointerDown: (e: React.PointerEvent) => { if (innerWidth < 640 && !(e.target as HTMLElement).closest("button")) { from.current = { y: e.clientY, t: e.timeStamp }; e.currentTarget.setPointerCapture(e.pointerId); } },
    onPointerMove: (e: React.PointerEvent) => { if (from.current) ref.current!.style.transform = `translateY(${Math.max(0, e.clientY - from.current.y)}px)`; },
    onPointerUp: (e: React.PointerEvent) => {
      const s = from.current, d = ref.current!;
      if (!s) return;
      from.current = null;
      const dy = e.clientY - s.y;
      if (dy > 110 || (dy > 30 && dy / Math.max(1, e.timeStamp - s.t) > 0.6)) return leave();
      d.animate([{ transform: d.style.transform }, { transform: "none" }], { duration: 250, easing: "cubic-bezier(.3,1.5,.5,1)" });
      d.style.transform = "";
    },
  };
  return (
    <dialog ref={ref} onCancel={(e) => { e.preventDefault(); leave(); }} onClick={(e) => e.target === ref.current && leave()} aria-label={title}
      className="feuille m-0 mt-auto max-h-[88dvh] w-full max-w-none overflow-y-auto rounded-t-[28px] bg-encre p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] text-papier backdrop:bg-nuit/75 sm:m-auto sm:max-w-lg sm:rounded-[28px]">
      <div {...pull} className="-mx-5 -mt-5 mb-1 touch-none px-5 pt-2"><span aria-hidden className="mx-auto mb-1 block h-1 w-10 rounded-full bg-ligne sm:hidden" /><div className="mb-2 flex items-center justify-between"><h2>{title}</h2><button type="button" aria-label="Fermer" onClick={leave} className="-mr-2 grid size-11 place-items-center text-brume"><X size={20} /></button></div></div>
      {children}
    </dialog>
  );
}

const ToastCtx = createContext<(m: string, bad?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function Toasts({ children }: { children: ReactNode }) {
  const [t, set] = useState<{ m: string; bad?: boolean; k: number } | null>(null);
  const show = useCallback((m: string, bad?: boolean) => set({ m, bad, k: Date.now() }), []);
  useEffect(() => { if (!t) return; const id = setTimeout(() => set(null), t.bad ? 7000 : 3500); return () => clearTimeout(id); }, [t]);
  return <ToastCtx.Provider value={show}>{children}
    <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-[calc(7rem+env(safe-area-inset-bottom))] z-50 flex justify-center px-4 lg:bottom-8">
      {t && <div key={t.k} className={cx("bulle pointer-events-auto max-w-md rounded-full px-5 py-3 font-medium shadow-lg", t.bad ? "bg-corail text-nuit" : "bg-papier text-nuit")} onClick={() => set(null)}>{t.m}</div>}
    </div></ToastCtx.Provider>;
}
