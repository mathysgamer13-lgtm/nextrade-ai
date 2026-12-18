import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { OctagonX, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Navigate, useParams } from "react-router";
import { api, del, post, put } from "../lib/api";
import { ago, dateTime, eur, num, pct } from "../lib/format";
import type { Asset, Check } from "../lib/types";
import { AssetPicker } from "./Charts";
import { Profils } from "../ui/Profils";
import { Serrure } from "../ui/scenes";
import { Bar, Roll, moving } from "../ui/motion";
import { Button, Checks, Empty, Field, Notice, Page, Query, Section, Sheet, Stat, Stats, Toggle, cx, tone, useToast } from "../ui/kit";

type Mode = "demo" | "live";
interface Gate { label: string; value: number; goal: number; ok: boolean }
interface Pos { ticker: string; name: string; quantity: number; available: number; value: number; pnl: number; cost: number }
interface Account { mode: Mode; cap_eur: number; autopilot: boolean; paused: boolean; pause_reason: string; synced_at: string | null; error: string; engaged: number; snapshot: { total?: number; cash?: number; invested?: number; unrealized?: number; positions?: Pos[] } }
interface BOrder { id: number; mode: Mode; symbol: string; ticker: string; name: string; side: "buy" | "sell"; quantity: number; amount_eur: number; origin: "manual" | "ia"; status: string; reason: string; error: string; created_at: string; expires_at: string | null; fill_value: number | null }
interface Data { owner: boolean; accounts: Account[]; gates: null | { live: Gate[]; live_ok: boolean; auto: Gate[]; auto_ok: boolean; virtual_return: number; benchmark_return: number | null }; orders: BOrder[]; phrase: string }

const STATUS: Record<string, [string, string]> = { proposed: ["À confirmer", "text-ambre"], sending: ["Envoi en cours", "text-ambre"], sent: ["Envoyé, en attente d'exécution", "text-ambre"], filled: ["Exécuté", "text-papier"], rejected: ["Refusé", "text-corail"], unknown: ["Sort inconnu, vérification en cours", "text-ambre"], expired: ["Expiré", "text-brume"], cancelled: ["Annulé", "text-brume"] };
const NAMES: Record<Mode, string> = { demo: "Démo courtier", live: "Argent réel" };

export default function Courtier() {
  const { mode } = useParams();
  const q = useQuery({ queryKey: ["broker"], queryFn: () => api<Data>("/broker"), refetchInterval: 20_000 });
  if (q.data && !q.data.owner && mode === "live") return <Navigate replace to="/courtier/demo" />;
  if (mode !== "demo" && mode !== "live") return q.data ? <Navigate replace to={`/courtier/${q.data.accounts.some((a) => a.mode === "live") ? "live" : "demo"}`} /> : null;
  const acc = q.data?.accounts.find((a) => a.mode === mode), g = q.data?.gates;
  return (
    <>
      {mode === "live" && <p role="note" className="relative z-10 flex items-center justify-center gap-2 bg-corail px-4 py-2 text-center text-[14px] font-semibold text-nuit"><ShieldAlert size={17} aria-hidden />{acc ? "Argent réel : c'est votre propre argent" : "Argent réel : vous pouvez tout perdre"}</p>}
      <Page key={mode} title={NAMES[mode]} scene={<Serrure hot={mode === "live"} rings={(mode === "live" ? [...(g?.live ?? []), ...(g?.auto ?? [])] : g?.live ?? []).map((x) => x.ok)} />}>
        <div className="mb-5"><Profils at={mode} /></div>
        <Query q={q} rows={6}>{(d) => acc ? <Compte a={acc} d={d} /> : mode === "demo" ? <Relier mode="demo" d={d} /> : <Avant d={d} />}</Query>
      </Page>
    </>
  );
}

function Verrous({ items }: { items: Gate[] }) {
  return <ul className="cascade">{items.map((x) => <li key={x.label} className="filet border-b py-3"><div className="mb-2 flex items-baseline justify-between gap-3"><span>{x.label}</span><span className={cx("chiffre text-[14px]", x.ok ? "text-perle" : "text-brume")}>{x.ok ? "Rempli" : x.goal > 1 ? `${x.value} sur ${x.goal}` : "Pas encore"}</span></div><Bar value={x.value / x.goal} h="h-1" /></li>)}</ul>;
}
function Danger() {
  return (
    <div className="mb-8 rounded-[26px] border border-corail/60 bg-corail/8 p-5">
      <p className="titre mb-3 text-[30px] font-medium leading-[1.1] text-corail">Ne faites pas confiance à cette IA avec votre argent</p>
      <ul className="max-w-prose list-disc space-y-2 pl-5 marker:text-corail">
        <li>Elle se trompe. Gagner en virtuel ne prouve pas qu'elle gagnera en réel.</li>
        <li>Vous pouvez perdre une partie ou la totalité de la somme engagée, parfois en quelques minutes.</li>
        <li>N'engagez jamais d'argent dont vous avez besoin, ni d'argent emprunté.</li>
        <li>Ce site est un projet personnel. Il n'est ni une banque, ni un conseiller financier agréé, et une panne peut empêcher une vente au bon moment.</li>
      </ul>
    </div>
  );
}
/** Profil réel pas encore relié : l'avertissement d'abord, les verrous ensuite, le formulaire seulement quand tout est ouvert. */
function Avant({ d }: { d: Data }) {
  return <div className="lg:grid lg:grid-cols-2 lg:gap-12"><div><Danger /></div><div>
    <Section title="Avant d'engager un euro"><p className="max-w-prose py-3 text-[14px] text-brume">Le compte démo du courtier utilise de l'argent fictif mais de vrais ordres. Il sert à vérifier que tout se passe bien, sans rien risquer.</p><Verrous items={d.gates?.live ?? []} /></Section>
    {d.gates?.live_ok ? <Relier mode="live" d={d} /> : <Notice kind="warn">Ce profil reste fermé tant que ces essais ne sont pas réussis. Commencez par « Démo courtier ».</Notice>}
  </div></div>;
}

function Relier({ mode, d }: { mode: Mode; d: Data }) {
  const qc = useQueryClient(), toast = useToast(), live = mode === "live";
  const [key, setKey] = useState(""), [secret, setSecret] = useState(""), [cap, setCap] = useState(live ? "50" : "1000"), [adult, setAdult] = useState(false), [phrase, setPhrase] = useState("");
  const money = Number(cap.replace(",", "."));
  const go = useMutation({ mutationFn: () => post(`/broker/${mode}/link`, { key, secret, cap_eur: money, adult, phrase }), onSuccess: () => { setKey(""); setSecret(""); qc.invalidateQueries({ queryKey: ["broker"] }); toast("Compte relié"); } });
  return (
    <div className={live ? "" : "lg:grid lg:grid-cols-2 lg:gap-12"}>
      {!live && <Section title="Comment ça marche">
        <p className="max-w-prose py-3 text-brume">L'IA continue d'apprendre sur votre capital virtuel. Quand elle achète ou vend une action ou un ETF, le même ordre, à l'échelle de votre plafond, part sur votre compte d'entraînement Trading 212. L'argent y est fictif.</p>
        <ol className="max-w-prose list-decimal space-y-2.5 pl-5 marker:text-perle"><li>Ouvrez un compte Trading 212 « Invest » en euros. Il faut avoir 18 ans.</li><li>Dans leur application, passez sur le compte d'entraînement (« Practice »).</li><li>Dans les réglages, rubrique API, créez une clé avec les droits de lecture du compte, du portefeuille, de l'historique et des instruments, et celui de passer des ordres.</li><li>Collez ici la clé et son secret. Ne les envoyez à personne, pas même dans la conversation avec l'IA.</li></ol>
        <p className="mt-4 max-w-prose text-[14px] text-brume">Les cryptos, les devises et les matières premières restent en virtuel : ce courtier ne les propose pas par cette voie.</p>
      </Section>}
      <Section title={live ? "Relier le compte réel" : "Relier le compte démo"}>
        <form className="pt-3" autoComplete="off" onSubmit={(e) => { e.preventDefault(); go.mutate(); }}>
          <Field label={`Clé API du compte ${live ? "réel" : "d'entraînement"}`} value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" autoCapitalize="none" spellCheck={false} required />
          <Field label="Secret de la clé" type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="new-password" required hint="Chiffré sur le serveur, jamais réaffiché." />
          <Field label="Somme confiée au maximum" suffix="€" inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} error={!(money >= 10) ? "10 € au minimum" : null} hint={money >= 10 ? `Jamais plus de ${eur(money / 4)} par ordre. Arrêt des achats si ${eur(money * 0.05)} sont perdus dans la journée.` : null} />
          {live && <><label className="filet mb-4 flex min-h-13 items-center gap-3 border-y py-2"><input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} className="size-5 accent-corail" />J'ai 18 ans ou plus et ce compte est à mon nom</label>
            <Field label={`Pour continuer, écrivez : ${d.phrase}`} value={phrase} onChange={(e) => setPhrase(e.target.value)} autoComplete="off" /></>}
          {go.error && <Notice kind="bad">{go.error.message}</Notice>}
          <Button type="submit" kind={live ? "danger" : "main"} className="w-full" busy={go.isPending} disabled={!(money >= 10) || live && (!adult || phrase.trim().toUpperCase() !== d.phrase)}>{live ? "Relier mon argent réel" : "Relier le compte démo"}</Button>
        </form>
      </Section>
    </div>
  );
}

function Compte({ a, d }: { a: Account; d: Data }) {
  const qc = useQueryClient(), toast = useToast(), live = a.mode === "live", s = a.snapshot;
  const [buy, setBuy] = useState(false), [gone, setGone] = useState(false), [cap, setCap] = useState<string | null>(null), [sell, setSell] = useState<Pos | null>(null);
  const opt = (ok: string) => ({ onSuccess: () => { qc.invalidateQueries({ queryKey: ["broker"] }); toast(ok); }, onError: (e: Error) => { qc.invalidateQueries({ queryKey: ["broker"] }); toast(e.message, true); } });
  const set = useMutation({ mutationFn: (b: object) => put(`/broker/${a.mode}`, b), ...opt("Réglage enregistré") });
  const stop = useMutation({ mutationFn: () => post("/broker/stop"), ...opt("Tout est arrêté") });
  const sync = useMutation({ mutationFn: () => post(`/broker/${a.mode}/sync`), ...opt("Compte actualisé") });
  const unlink = useMutation({ mutationFn: () => del(`/broker/${a.mode}/link`), ...opt("Compte retiré, clés effacées"), onSettled: () => setGone(false) });
  const orders = d.orders.filter((o) => o.mode === a.mode), now = Date.now();
  const todo = orders.filter((o) => o.status === "proposed" && (!o.expires_at || +new Date(o.expires_at) > now));
  const symbol = (p: Pos) => orders.find((o) => o.ticker === p.ticker)?.symbol;
  return (
    <>
      {a.paused && <Notice kind="bad" action={<button type="button" className="shrink-0 text-perle" onClick={() => set.mutate({ paused: false })}>Reprendre</button>}>Achats arrêtés. {a.pause_reason}</Notice>}
      {a.error && <Notice kind="warn">Le courtier ne répond pas correctement : {a.error}</Notice>}
      <p className="text-brume">{live ? "Valeur du compte réel" : "Valeur du compte démo, en argent fictif"}</p>
      <p className="titre text-[56px] font-medium leading-none lg:text-[84px]">{s.total != null ? <Roll text={eur(s.total)} /> : "Inconnue"}</p>
      <p className="mt-2 text-[13px] text-brume">{a.synced_at ? `Relevé ${ago(a.synced_at)}` : "Pas encore relevé"}. <button type="button" className="min-h-11 text-perle" disabled={sync.isPending} onClick={() => sync.mutate()}>Actualiser</button></p>
      <Stats><Stat label="Disponible">{eur(s.cash)}</Stat><Stat label="Investi">{eur(s.invested)}</Stat><Stat label="Plus-value latente" tone={tone(s.unrealized)}>{eur(s.unrealized, true)}</Stat></Stats>
      <div className="mb-8"><div className="mb-2 flex justify-between text-[14px]"><span className="text-brume">Engagé par l'application</span><span className="chiffre">{eur(a.engaged)} sur {eur(a.cap_eur)}</span></div><Bar value={a.engaged / a.cap_eur} className={live ? "bg-corail" : "nacre"} /></div>
      {!!todo.length && <Section title="À confirmer">{todo.map((o) => <Proposition key={o.id} o={o} />)}</Section>}
      <div className="mb-10 flex gap-3"><Button kind="main" className="flex-1" disabled={a.paused} onClick={() => setBuy(true)}>Acheter</Button><Button kind="danger" className="flex-1" busy={stop.isPending} onClick={() => stop.mutate()}><OctagonX size={18} />Tout arrêter</Button></div>
      <div className="lg:grid lg:grid-cols-2 lg:gap-12"><div>
        <Section title="Positions">{s.positions?.length ? s.positions.map((p) => { const x = symbol(p); return <div key={p.ticker} className="filet flex items-center justify-between gap-3 border-b py-3"><div className="min-w-0"><p className="truncate">{p.name}</p><p className="chiffre text-[13px] text-brume">{num(p.quantity, 4)} titres{!x && ", achetés hors de l'application"}</p></div><div className="flex shrink-0 items-center gap-3"><span className="chiffre text-right">{eur(p.value)}<span className={cx("block text-[13px]", tone(p.pnl))}>{eur(p.pnl, true)}</span></span>{x && <Button kind="outline" className="px-4!" onClick={() => setSell(p)}>Vendre</Button>}</div></div>; }) : <Empty>Aucune position sur ce compte.</Empty>}</Section>
        <Section title="Derniers ordres">{orders.length ? orders.slice(0, 20).map((o) => <div key={o.id} className="filet border-b py-3"><div className="flex justify-between gap-3"><span className="truncate">{o.side === "buy" ? "Achat" : "Vente"} {o.name}</span><span className="chiffre shrink-0">{eur(o.fill_value ?? o.amount_eur)}</span></div><p className="text-[13px] text-brume"><span className={STATUS[o.status]?.[1]}>{STATUS[o.status]?.[0] ?? o.status}</span>, {o.origin === "ia" ? "décidé par l'IA" : "demandé par vous"}, {dateTime(o.created_at)}</p>{o.error && <p className="text-[13px] text-brume">{o.error}</p>}</div>) : <Empty>Aucun ordre pour l'instant.</Empty>}</Section>
      </div><div>
        <Section title="L'IA sur ce compte">
          <p className="max-w-prose py-3 text-[14px] text-brume">C'est la même IA que sur votre capital virtuel : elle y apprend de ses erreurs, et ses décisions sur les actions et les ETF sont reprises ici, à l'échelle de votre plafond.</p>
          {live ? <>
            <Notice kind="warn">Les ventes attendent aussi votre accord, même pour limiter une perte. Aucun stop n'est posé chez le courtier : surveillez vos notifications.</Notice>
            <Toggle label="Acheter sans me demander" detail={d.gates?.auto_ok ? "Les conditions sont remplies. Le risque de perte reste entier." : "Verrouillé : l'IA propose, vous confirmez chaque ordre"} checked={a.autopilot && !!d.gates?.auto_ok} disabled={!d.gates?.auto_ok || set.isPending} onChange={(v) => set.mutate({ autopilot: v })} />
            <h3 className="pb-1 pt-5 font-semibold">Ce qu'elle doit d'abord prouver</h3><Verrous items={d.gates?.auto ?? []} />
            <p className="pt-3 text-[13px] text-brume">Résultat virtuel {pct(d.gates?.virtual_return)}{d.gates?.benchmark_return != null && `, contre ${pct(d.gates.benchmark_return)} pour un ETF monde sur la même période`}.</p></>
            : <Toggle label="Reprendre les ordres de l'IA" detail="Envoyés automatiquement, avec l'argent fictif du compte démo" checked={a.autopilot} disabled={set.isPending} onChange={(v) => set.mutate({ autopilot: v })} />}
        </Section>
        {!live && d.owner && <Section title="Vers l'argent réel"><Verrous items={d.gates?.live ?? []} /></Section>}
        {!d.owner && <Section title="Et l'argent réel ?"><p className="max-w-prose py-3 text-[14px] text-brume">Ce site ne passe jamais d'ordre avec votre argent réel : ce serait un service d'investissement réglementé. Si vous décidez d'investir pour de vrai, c'est vous qui passez vos ordres, dans l'application de votre courtier, sous votre propre responsabilité.</p></Section>}
        <Section title="Réglages"><button type="button" className="filet flex min-h-13 w-full items-center justify-between border-b" onClick={() => setCap(String(a.cap_eur))}><span>Somme confiée au maximum</span><span className="chiffre text-perle">{eur(a.cap_eur)}</span></button><button type="button" className="filet min-h-13 w-full border-b text-left text-corail" onClick={() => setGone(true)}>Retirer ce compte et effacer ses clés</button></Section>
      </div></div>
      {buy && <Achat mode={a.mode} onClose={() => setBuy(false)} />}
      {sell && <Ordre mode={a.mode} symbol={symbol(sell)!} name={sell.name} side="sell" onClose={() => setSell(null)} />}
      {cap != null && <Sheet title="Somme confiée au maximum" onClose={() => setCap(null)}><form onSubmit={(e) => { e.preventDefault(); set.mutate({ cap_eur: Number(cap.replace(",", ".")) }); setCap(null); }}><Field label="Plafond" suffix="€" inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} hint="Baisser le plafond ne vend rien : cela bloque les nouveaux achats." /><Button type="submit" kind="main" className="w-full" disabled={!(Number(cap.replace(",", ".")) >= 10)}>Enregistrer</Button></form></Sheet>}
      {gone && <Sheet title="Retirer ce compte" onClose={() => setGone(false)}><p className="mb-4 text-brume">Vos actions restent chez Trading 212 : seul le lien est coupé. Pensez à supprimer aussi la clé API dans leur application.</p><div className="flex gap-3"><Button className="flex-1" onClick={() => setGone(false)}>Garder</Button><Button kind="danger" className="flex-1" busy={unlink.isPending} onClick={() => unlink.mutate()}>Retirer</Button></div></Sheet>}
    </>
  );
}

/** L'ordre part seulement si le doigt reste posé jusqu'au bout. Au clavier : maintenir Entrée ou Espace. */
function Maintenir({ children, onDone, hot, busy }: { children: ReactNode; onDone: () => void; hot?: boolean; busy?: boolean }) {
  const bar = useRef<HTMLElement>(null), run = useRef<{ a: Animation; t: ReturnType<typeof setTimeout> } | null>(null);
  const HOLD = 1100;
  const end = () => { if (!run.current) return; clearTimeout(run.current.t); run.current.a.cancel(); run.current = null; };
  const start = () => {
    if (run.current || busy) return;
    const a = bar.current!.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: moving() ? HOLD : 1, delay: 0, fill: "forwards" });
    run.current = { a, t: setTimeout(() => { end(); navigator.vibrate?.(20); onDone(); }, HOLD) };
  };
  useEffect(() => end, []);
  const key = (e: React.KeyboardEvent) => e.key === "Enter" || e.key === " ";
  return <button type="button" disabled={busy} aria-busy={busy} onPointerDown={start} onPointerUp={end} onPointerLeave={end} onPointerCancel={end} onContextMenu={(e) => e.preventDefault()} onBlur={end} onKeyDown={(e) => { if (key(e)) { e.preventDefault(); if (!e.repeat) start(); } }} onKeyUp={(e) => key(e) && end()}
    className={cx("maintien min-h-13 w-full rounded-full border font-semibold disabled:opacity-45", hot ? "border-corail" : "border-perle/60")}><i ref={bar} aria-hidden className={hot ? "bg-corail" : "nacre"} /><span className={cx("relative", hot ? "text-papier" : "text-white mix-blend-difference")}>{busy ? "Envoi" : children}</span></button>;
}
function useSend() {
  const qc = useQueryClient(), toast = useToast();
  const after = () => qc.invalidateQueries({ queryKey: ["broker"] });
  return {
    send: useMutation({ mutationFn: (id: number) => post<BOrder>(`/broker/orders/${id}/confirm`), onSuccess: (o) => toast(STATUS[o.status]?.[0] ?? "Ordre envoyé", o.status === "rejected"), onError: (e: Error) => toast(e.message, true), onSettled: after }),
    drop: useMutation({ mutationFn: (id: number) => post(`/broker/orders/${id}/cancel`), onSuccess: () => toast("Ordre écarté"), onError: (e: Error) => toast(e.message, true), onSettled: after }),
  };
}
function Proposition({ o }: { o: BOrder }) {
  const { send, drop } = useSend(), live = o.mode === "live";
  return (
    <div className={cx("bulle my-3 rounded-[24px] p-5", live ? "border border-corail/50 bg-corail/6" : "verre")}>
      <p className="text-[13px] text-brume">{o.origin === "ia" ? "L'IA propose" : "Vous avez préparé"}{o.expires_at && `, valable jusqu'à ${new Date(o.expires_at).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}`}</p>
      <p className="mt-1 text-[18px] font-semibold">{o.side === "buy" ? "Acheter" : "Vendre"} {o.name}</p><p className="titre text-[34px] leading-tight">{eur(o.amount_eur)}</p>
      {o.reason && <p className="mb-4 mt-1 text-[14px] text-brume">{o.reason}</p>}
      <Maintenir hot={live} busy={send.isPending} onDone={() => send.mutate(o.id)}>{live ? "Maintenir pour engager mon argent" : "Maintenir pour confirmer"}</Maintenir>
      <button type="button" className="mt-1 min-h-11 w-full text-brume" disabled={drop.isPending || send.isPending} onClick={() => drop.mutate(o.id)}>Écarter</button>
    </div>
  );
}
function Achat({ mode, onClose }: { mode: Mode; onClose: () => void }) {
  const [a, setA] = useState<Asset | null>(null);
  return a ? <Ordre mode={mode} symbol={a.symbol} name={a.name} side="buy" onClose={onClose} /> : <Sheet title="Que voulez-vous acheter ?" onClose={onClose}><AssetPicker label="Action ou ETF" tradable onPick={setA} /></Sheet>;
}
function Ordre({ mode, symbol, name, side, onClose }: { mode: Mode; symbol: string; name: string; side: "buy" | "sell"; onClose: () => void }) {
  const [amount, setAmount] = useState("20"), qc = useQueryClient(), { send } = useSend(), live = mode === "live";
  const amt = Number(amount.replace(",", "."));
  const ask = useMutation({ mutationFn: () => post<{ order: BOrder; checks: Check[]; ok: boolean }>(`/broker/${mode}/orders`, { symbol, side, amount_eur: side === "buy" ? amt : undefined, order_id: crypto.randomUUID() }), onSuccess: () => qc.invalidateQueries({ queryKey: ["broker"] }) });
  useEffect(() => { if (side === "sell") ask.mutate(); }, []);
  const r = ask.data;
  return (
    <Sheet title={`${side === "buy" ? "Acheter" : "Vendre"} ${name}`} onClose={onClose}>
      {side === "buy" && !r && <form onSubmit={(e) => { e.preventDefault(); ask.mutate(); }}><Field label="Montant" suffix="€" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /><Button type="submit" kind="main" className="w-full" busy={ask.isPending} disabled={!(amt > 0)}>Vérifier l'ordre</Button></form>}
      {side === "sell" && ask.isPending && <p className="py-4 text-brume">Vérification de l'ordre</p>}
      {ask.error && <div className="mt-4"><Notice kind="bad">{ask.error.message}</Notice></div>}
      {r && <><p className="titre text-[40px] leading-tight">{eur(r.order.amount_eur)}</p><p className="mb-3 text-brume">{num(r.order.quantity, 4)} titres environ, au prix du marché</p><Checks items={r.checks} all={!r.ok} />
        <div className="mt-5">{r.ok ? <Maintenir hot={live} busy={send.isPending} onDone={() => send.mutate(r.order.id, { onSettled: onClose })}>{live ? "Maintenir pour engager mon argent" : "Maintenir pour confirmer"}</Maintenir> : <p className="font-medium text-corail">Cet ordre est refusé</p>}</div></>}
    </Sheet>
  );
}
