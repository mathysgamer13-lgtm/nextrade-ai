import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Check, Trash2, Undo2, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
import { useEngine } from "../app";
import { api, del, post } from "../lib/api";
import { eur, share } from "../lib/format";
import { Perle } from "./Perle";
import { Bar, moving } from "./motion";
import { Button, Failure, Skeleton, cx, useToast } from "./kit";

interface Card { side: "buy" | "sell"; symbol: string; name: string; amount_eur?: number; fraction?: number; done?: boolean; failed?: boolean; result?: string }
interface Message { id: number; at: string; role: "moi" | "ia"; text: string; cards: Card[]; can_undo: boolean; undone: boolean }
export interface Mandate { goal: { eur: number; done: number; by: string } | null; prefer: { symbol: string; name: string }[]; avoid: { symbol: string; name: string }[]; max_order_eur: number | null; take_gain: number | null; reserve_eur: number | null; markets: string[] }
interface Chat { messages: Message[]; mandate: Mandate }

const IDEES = ["Fais 50 € de bénéfice ce mois-ci", "Investis dans la tech", "Évite les cryptos", "Achète 50 € d'Apple", "Encaisse tes bénéfices à 10 %", "Pas plus de 100 € par achat", "Sois plus prudent", "Pourquoi n'achètes-tu rien ?", "Qu'as-tu appris ?", "Combien as-tu gagné ?"];
export const useChat = (enabled = true) => useQuery({ queryKey: ["chat"], queryFn: () => api<Chat>("/chat"), enabled, staleTime: 30_000 });
export const openChat = () => window.dispatchEvent(new Event("nt:parler"));

/** La réponse se forme mot après mot, comme une buée qui se dissipe. */
function Reveal({ text, live }: { text: string; live: boolean }) {
  return live && moving() ? <><span className="sr-only">{text}</span><span aria-hidden>{text.split(/(?<=\s)/).map((w, i) => <span key={i} className="mot" style={{ animationDelay: `${Math.min(i * 28, 1600)}ms` }}>{w}</span>)}</span></> : <>{text}</>;
}

export function Discussion({ className, onClose }: { className?: string; onClose?: () => void }) {
  const qc = useQueryClient(), toast = useToast(), engine = useEngine().data;
  const q = useChat();
  const [text, setText] = useState(""), [fresh, setFresh] = useState(0);
  const list = useRef<HTMLDivElement>(null), first = useRef(true);
  const refresh = () => ["portfolio", "engine", "settings", "trades", "equity", "opportunities", "assets"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const patch = (m: Message, mandate?: Mandate) => qc.setQueryData<Chat>(["chat"], (c) => c && { messages: c.messages.map((x) => x.id === m.id ? m : x), mandate: mandate ?? c.mandate });
  const say = useMutation({
    mutationFn: (t: string) => post<Chat>("/chat", { text: t }),
    onSuccess: (r) => { qc.setQueryData<Chat>(["chat"], (c) => ({ messages: [...(c?.messages ?? []), ...r.messages], mandate: r.mandate })); setFresh(r.messages[1].id); refresh(); },
    onError: (e: Error, t) => { setText(t); toast(e.message, true); },
  });
  const undo = useMutation({ mutationFn: (id: number) => post<{ message: Message; mandate: Mandate }>(`/chat/${id}/undo`), onSuccess: (r) => { patch(r.message, r.mandate); refresh(); toast("Consigne annulée"); }, onError: (e: Error) => toast(e.message, true) });
  const confirm = useMutation({ mutationFn: (x: { id: number; i: number }) => post<{ message: Message }>(`/chat/${x.id}/cards/${x.i}/confirm`), onSuccess: (r) => { patch(r.message); refresh(); }, onError: (e: Error) => { toast(e.message, true); qc.invalidateQueries({ queryKey: ["chat"] }); } });
  const clear = useMutation({ mutationFn: () => del("/chat"), onSuccess: () => qc.invalidateQueries({ queryKey: ["chat"] }) });
  const send = (t: string) => { const v = t.trim(); if (!v || say.isPending) return; setText(""); say.mutate(v); };
  const n = q.data?.messages.length ?? 0;
  useLayoutEffect(() => { const l = list.current; if (!l || !q.data) return; l.scrollTo({ top: l.scrollHeight, behavior: first.current || !moving() ? "auto" : "smooth" }); first.current = false; }, [n, say.isPending, !!q.data]);
  const m = q.data?.mandate;
  return (
    <div className={cx("flex min-h-0 flex-col", className)}>
      <div className="flex shrink-0 items-center gap-3 pb-2">
        <Perle size={64} energy={say.isPending ? 1 : 0.2} className="-ml-1.5 shrink-0" />
        <div className="min-w-0 flex-1"><h2 className="titre text-[24px]! font-medium leading-tight">Parler à l'IA</h2><p className="truncate text-[13px] text-brume">{say.isPending ? "Elle réfléchit" : engine?.ai_enabled ? "Elle applique vos consignes sur le capital virtuel" : "Elle est suspendue, mais elle vous écoute"}</p></div>
        {n > 0 && <button type="button" aria-label="Effacer la conversation" className="grid size-11 place-items-center text-brume" onClick={() => clear.mutate()}><Trash2 size={18} /></button>}
        {onClose && <button type="button" aria-label="Fermer" className="-mr-2 grid size-11 place-items-center text-brume" onClick={onClose}><X size={21} /></button>}
      </div>
      {m && <Consignes m={m} drop={send} />}
      <div ref={list} role="log" aria-label="Conversation" className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain py-3 [scrollbar-width:none]">
        {q.error ? <Failure error={q.error} retry={() => q.refetch()} /> : !q.data ? <Skeleton rows={3} /> : <>
          {!n && !say.isPending && <div className="flex min-h-full flex-col justify-end pb-2"><p className="titre mb-5 max-w-[17ch] text-[31px] font-medium leading-[1.15]"><Reveal live text="Dites-moi ce que vous voulez, avec vos mots." /></p>
            <div className="cascade">{IDEES.slice(0, 6).map((t) => <button key={t} type="button" onClick={() => send(t)} className="filet flex min-h-12 w-full items-center justify-between gap-3 border-t text-left text-brume transition-colors active:text-papier">{t}<ArrowUp size={16} className="shrink-0 rotate-45 text-perle" aria-hidden /></button>)}</div></div>}
          {q.data.messages.map((x) => x.role === "moi"
            ? <div key={x.id} className="bulle nacre ml-auto w-fit max-w-[84%] rounded-[22px] rounded-br-md px-4 py-2.5 text-nuit">{x.text}</div>
            : <div key={x.id} className="max-w-[92%]">
              <p className={cx("whitespace-pre-line", x.undone && "line-clamp-2 text-brume")}><Reveal text={x.text} live={x.id === fresh} /></p>
              {x.cards.map((c, i) => <Ticket key={i} c={c} busy={confirm.isPending && confirm.variables?.id === x.id && confirm.variables.i === i} off={confirm.isPending} go={() => confirm.mutate({ id: x.id, i })} />)}
              {x.can_undo && !x.undone && <button type="button" disabled={undo.isPending} className="flex min-h-11 items-center gap-1.5 text-[14px] text-perle" onClick={() => undo.mutate(x.id)}><Undo2 size={15} />Annuler cette consigne</button>}
              {x.undone && <p className="pt-1 text-[13px] text-brume">Annulée</p>}
            </div>)}
          {say.isPending && <><div className="bulle nacre ml-auto w-fit max-w-[84%] rounded-[22px] rounded-br-md px-4 py-2.5 text-nuit">{say.variables}</div><div className="flex gap-1.5 py-2" aria-label="L'IA réfléchit">{[0, 1, 2].map((i) => <span key={i} className="perlette nacre size-2.5 rounded-full" style={{ animationDelay: `${i * 140}ms` }} />)}</div></>}
        </>}
      </div>
      <div className={cx("-mx-5 flex shrink-0 gap-2 overflow-x-auto px-5 py-2 [scrollbar-width:none]", !n && "invisible h-2")}>{IDEES.map((t) => <button key={t} type="button" disabled={say.isPending} onClick={() => send(t)} className="verre min-h-10 shrink-0 rounded-full px-4 text-[14px] text-brume transition-transform active:scale-95">{t}</button>)}</div>
      <form className="flex shrink-0 items-center gap-2 rounded-full border border-ligne bg-nuit p-1.5 transition-colors focus-within:border-perle" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input aria-label="Votre message" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} enterKeyHint="send" autoComplete="off" placeholder="Investis dans…" className="min-h-11 min-w-0 flex-1 bg-transparent px-4 outline-none" />
        <button type="submit" aria-label="Envoyer" disabled={!text.trim() || say.isPending} className="nacre grid size-11 shrink-0 place-items-center rounded-full text-nuit transition-transform active:scale-90 disabled:opacity-35"><ArrowUp size={21} strokeWidth={2.4} /></button>
      </form>
    </div>
  );
}

/** Ordre préparé : un billet à détacher. Rien n'est exécuté avant l'appui. */
function Ticket({ c, go, busy, off }: { c: Card; go: () => void; busy: boolean; off: boolean }) {
  const buy = c.side === "buy";
  return (
    <div className="billet bulle verre mt-3 flex items-stretch rounded-[20px]">
      <div className="min-w-0 flex-1 p-4"><p className="text-[13px] text-brume">{buy ? "Achat virtuel" : "Vente virtuelle"}</p><p className="truncate font-semibold">{c.name}</p>
        <p className="titre text-[25px] leading-tight">{buy ? eur(c.amount_eur) : c.fraction === 1 ? "Toute la position" : share(c.fraction ?? 1)}</p>
        {c.done && <p className={cx("souffle mt-1 text-[14px]", c.failed ? "text-corail" : "text-brume")}>{c.result}</p>}</div>
      <div className="grid w-28 shrink-0 place-items-center border-l border-dashed border-ligne p-3">{c.done ? c.failed ? <X size={30} className="text-corail" aria-label="Refusé" /> : <Check size={34} className="bulle text-perle" aria-label="Exécuté" />
        : <Button kind="main" className="px-4!" busy={busy} disabled={off} onClick={go}>{buy ? "Acheter" : "Vendre"}</Button>}</div>
    </div>
  );
}

const MARCHES: Record<string, string> = { crypto: "cryptos", stock: "actions", etf: "ETF", forex: "devises", commodity: "matières premières" };
/** Consignes en cours. La croix envoie la phrase qui les retire : tout passe par la conversation. */
function Consignes({ m, drop }: { m: Mandate; drop: (t: string) => void }) {
  const items: [string, string][] = [];
  m.prefer.forEach((a) => items.push([`Priorité : ${a.name}`, `Oublie ${a.symbol}`]));
  m.avoid.forEach((a) => items.push([`Éviter : ${a.name}`, `Oublie ${a.symbol}`]));
  if (m.max_order_eur) items.push([`${eur(m.max_order_eur)} max par achat`, "Oublie le montant maximum"]);
  if (m.take_gain) items.push([`Encaisser à +${Math.round(m.take_gain * 100)} %`, "Oublie l'encaissement des bénéfices"]);
  if (m.reserve_eur) items.push([`${eur(m.reserve_eur)} de côté`, "Oublie la réserve"]);
  Object.keys(MARCHES).filter((k) => !m.markets.includes(k)).forEach((k) => items.push([`Pas de ${MARCHES[k]}`, `Tu peux investir dans les ${MARCHES[k]}`]));
  const g = m.goal;
  if (!g && !items.length) return null;
  return (
    <div className="filet shrink-0 border-y py-2.5">
      {g && <div className="flex items-center gap-3 pb-1"><div className="min-w-0 flex-1"><div className="mb-1.5 flex justify-between gap-3 text-[14px]"><span className="truncate">Objectif : {eur(g.eur)}{g.by && <span className="text-brume"> avant le {g.by.slice(8)}/{g.by.slice(5, 7)}</span>}</span><span className="chiffre text-brume">{eur(g.done, true)}</span></div><Bar value={Math.max(0, Math.min(1, g.done / g.eur))} /></div>
        <button type="button" aria-label="Retirer l'objectif" className="grid size-11 place-items-center text-brume" onClick={() => drop("Oublie l'objectif")}><X size={16} /></button></div>}
      {!!items.length && <div className="-mx-5 flex gap-2 overflow-x-auto px-5 [scrollbar-width:none]">{items.map(([l, t]) => <span key={l} className="bulle flex min-h-9 shrink-0 items-center rounded-full border border-ligne pl-3.5 text-[13px]">{l}<button type="button" aria-label={`Retirer : ${l}`} className="grid size-9 place-items-center text-brume" onClick={() => drop(t)}><X size={14} /></button></span>)}</div>}
    </div>
  );
}

/** Perle flottante, présente sur tous les écrans : ouvre la conversation, qui jaillit d'elle. */
export function Parleur() {
  const { pathname } = useLocation(), [open, setOpen] = useState(false), [away, setAway] = useState(false);
  useEffect(() => { const f = () => setOpen(true); addEventListener("nt:parler", f); return () => removeEventListener("nt:parler", f); }, []);
  useEffect(() => { setOpen(false); setAway(false); }, [pathname]);
  // Se retire pendant la lecture, revient dès qu'on remonte.
  useEffect(() => { let y = scrollY; const f = () => { if (Math.abs(scrollY - y) < 12) return; setAway(scrollY > y && scrollY > 80); y = scrollY; }; addEventListener("scroll", f, { passive: true }); return () => removeEventListener("scroll", f); }, []);
  if (pathname === "/parler") return null;
  return <>
    <button type="button" aria-label="Parler à l'IA" onClick={() => setOpen(true)} className={cx("goutte fixed bottom-[calc(5.4rem+env(safe-area-inset-bottom)*.7)] right-4 z-30 size-14 rounded-full transition-transform duration-300 active:scale-85 lg:bottom-8 lg:right-8", (open || away) && "scale-0")}><span aria-hidden className="goutte-dots"><i /><i /><i /></span></button>
    {open && <Volet onClose={() => setOpen(false)} />}
  </>;
}
function Volet({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!, v = window.visualViewport;
    d.showModal(); document.body.style.overflow = "hidden";
    // Le clavier de l'iPhone recouvre le bas de la page : la feuille suit la zone réellement visible.
    const fit = () => { if (!v) return; d.style.setProperty("--vh", `${v.height}px`); d.style.setProperty("--kb", `${Math.max(0, innerHeight - v.height - v.offsetTop)}px`); };
    fit(); v?.addEventListener("resize", fit); v?.addEventListener("scroll", fit);
    return () => { v?.removeEventListener("resize", fit); v?.removeEventListener("scroll", fit); document.body.style.overflow = ""; d.close(); };
  }, []);
  const leave = () => {
    if (!moving()) return onClose();
    ref.current!.animate([{ clipPath: "circle(140vmax at calc(100% - 46px) calc(100% - 40px))", opacity: 1 }, { clipPath: "circle(0 at calc(100% - 46px) calc(100% - 40px))", opacity: 0.6 }], { duration: 260, easing: "ease-in", fill: "forwards" }).onfinish = onClose;
  };
  return (
    <dialog ref={ref} aria-label="Parler à l'IA" onCancel={(e) => { e.preventDefault(); leave(); }} onClick={(e) => e.target === ref.current && leave()}
      className="volet m-0 mb-(--kb,0px) ml-auto mt-auto h-[min(calc(var(--vh,100dvh)-3.5rem),46rem)] max-h-none w-full max-w-none overflow-hidden rounded-t-[30px] bg-encre p-0 text-papier backdrop:bg-nuit/75 sm:mb-6 sm:mr-6 sm:max-w-md sm:rounded-[30px]">
      <Discussion onClose={leave} className="h-full px-5 pb-[calc(.9rem+env(safe-area-inset-bottom)*.6)] pt-3" />
    </dialog>
  );
}
