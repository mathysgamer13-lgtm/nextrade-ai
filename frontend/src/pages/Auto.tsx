import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pause, Play } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router";
import { api, post, put } from "../lib/api";
import { MARKETS, ORIGINS, dateTime, eur, tone } from "./shared";
import type { AllSettings, Check, Engine, Market, Origin, Portfolio } from "../lib/types";
import { useEngine } from "../app";
import { PositionRow } from "./Portfolio";
import { Perle } from "../ui/Perle";
import { Button, Checks, Empty, Notice, Page, Query, Section, Segmented, Sheet, Stat, Stats, Toggle, cx, useToast } from "../ui/kit";

/** Trois niveaux d'engagement. Ils modifient les limites du Risk Manager et le score exigé. */
const PROFILES = {
  prudent: { label: "Prudent", text: "Souvent 40 à 120 € par achat pour 1 000 € de capital. Peu de pertes possibles, peu de gains aussi.", risk: { risk_per_trade: 0.01, max_position: 0.2, max_exposure: 0.8, max_daily_loss: 0.03, max_drawdown: 0.15 }, score: 60 },
  equilibre: { label: "Équilibré", text: "Souvent 80 à 240 € par achat pour 1 000 € de capital. Achats bloqués après 20 % de perte totale.", risk: { risk_per_trade: 0.02, max_position: 0.25, max_exposure: 0.9, max_daily_loss: 0.05, max_drawdown: 0.2 }, score: 55 },
  dynamique: { label: "Dynamique", text: "Souvent 180 à 290 € par achat pour 1 000 € de capital, presque tout peut être investi. Les pertes peuvent atteindre 30 % avant l'arrêt automatique.", risk: { risk_per_trade: 0.045, max_position: 0.3, max_exposure: 0.95, max_daily_loss: 0.08, max_drawdown: 0.3 }, score: 50 },
} as const;
type Profile = keyof typeof PROFILES;
const profileOf = (s: AllSettings): Profile | null => (Object.keys(PROFILES) as Profile[]).find((k) => PROFILES[k].score === s.auto.min_score && Object.entries(PROFILES[k].risk).every(([a, b]) => Math.abs(s.risk[a] - b) < 1e-9)) ?? null;

export interface Decision { id: number; at: string; symbol: string; name: string; side: "buy" | "sell"; origin: Origin; outcome: "executed" | "rejected" | "skipped"; amount_eur: number | null; reason: string; checks: Check[]; strategy: string; score: number | null; pnl: number | null }
export function DecisionRow({ d }: { d: Decision }) {
  const [open, set] = useState(false);
  return <><button type="button" onClick={() => set(true)} className="filet block min-h-14 w-full border-b py-2.5 text-left active:bg-encre"><span className="flex justify-between gap-3"><span className="truncate">{d.side === "buy" ? "Achat" : "Vente"} {d.name}</span><span className={cx("shrink-0", { executed: "text-emeraude", rejected: "text-corail", skipped: "text-brume" }[d.outcome])}>{{ executed: "Exécuté", rejected: "Refusé", skipped: "Écarté" }[d.outcome]}</span></span><span className="line-clamp-2 text-[13px] text-brume">{dateTime(d.at)}, {ORIGINS[d.origin]}. {d.reason}</span></button>
    {open && <Sheet title={`${d.side === "buy" ? "Achat" : "Vente"} ${d.name}`} onClose={() => set(false)}><p className="mb-1">{d.reason}</p><p className="mb-4 text-[13px] text-brume">{dateTime(d.at)}{d.amount_eur != null && `, ${eur(d.amount_eur)}`}{d.score != null && `, score ${Math.round(d.score)}`}</p>{d.checks.length ? <Checks items={d.checks} all /> : d.outcome === "skipped" ? <p className="text-brume">Signal écarté avant de proposer un ordre.</p> : <p className="text-brume">Sortie de protection : exécutée sans contrôle préalable, car elle réduit le risque.</p>}</Sheet>}</>;
}
/** Commande principale : on fait glisser la perle pour confier la main à l'IA, ou la reprendre. Un appui ou la touche Entrée suffisent aussi. */
function Glissiere({ on, busy, onChange }: { on: boolean; busy: boolean; onChange: (v: boolean) => void }) {
  const box = useRef<HTMLButtonElement>(null), from = useRef<number | null>(null), moved = useRef(false);
  const [x, setX] = useState<number | null>(null);
  const range = () => (box.current?.offsetWidth ?? 0) - 64, at = x ?? (on ? 1 : 0);
  return (
    <button ref={box} type="button" role="switch" aria-checked={on} aria-label="IA active" disabled={busy} className="verre relative h-18 w-full touch-pan-y select-none overflow-hidden rounded-full"
      onPointerDown={(e) => { from.current = e.clientX - at * range(); moved.current = false; e.currentTarget.setPointerCapture(e.pointerId); }}
      onPointerMove={(e) => { if (from.current == null) return; const v = Math.min(1, Math.max(0, (e.clientX - from.current) / range())); if (Math.abs(v - (on ? 1 : 0)) > 0.04) moved.current = true; setX(v); }}
      onPointerUp={() => { from.current = null; const v = x ?? at; setX(null); if (moved.current && (v > 0.5) !== on) onChange(!on); }} onPointerCancel={() => { from.current = null; setX(null); }}
      onClick={() => { if (!moved.current) onChange(!on); moved.current = false; }}>
      <span aria-hidden className={cx("nacre moire absolute inset-0 origin-left", x == null && "transition-opacity duration-700")} style={{ opacity: at }} />
      <span aria-hidden className={cx("absolute inset-0 grid place-items-center text-[17px] font-semibold", at > 0.5 ? "pr-14 text-nuit" : "pl-14 text-papier")}>{busy ? "Un instant" : on ? "IA active" : "Glisser pour activer l'IA"}</span>
      <span aria-hidden className={cx("absolute left-1 top-1 grid size-16 place-items-center rounded-full bg-nuit text-perle shadow-xl", x == null && "transition-[left] duration-600 ease-vif")} style={{ left: `calc(.25rem + ${at} * (100% - 4.5rem))` }}>{on ? <Pause size={22} /> : <Play size={22} />}</span>
    </button>
  );
}
export default function Auto() {
  const qc = useQueryClient(), toast = useToast();
  const e = useEngine();
  const pf = useQuery({ queryKey: ["portfolio"], queryFn: () => api<Portfolio>("/portfolio"), refetchInterval: 30_000 });
  const st = useQuery({ queryKey: ["settings"], queryFn: () => api<AllSettings>("/settings") });
  const dec = useQuery({ queryKey: ["decisions", "all"], queryFn: () => api<Decision[]>("/brain/decisions?limit=15"), refetchInterval: 60_000 });
  const toggle = useMutation({ mutationFn: (enabled: boolean) => post<Engine>("/engine/ai", { enabled }), onSuccess: (d) => { qc.setQueryData(["engine"], d); toast(d.ai_enabled ? "IA activée" : "IA suspendue"); }, onError: (x) => toast(x.message, true) });
  const run = useMutation({ mutationFn: () => post<{ status: string }>("/engine/run"), onSuccess: (d) => { toast(d.status === "busy" ? "Une analyse est déjà en cours" : "Analyse lancée"); setTimeout(() => qc.invalidateQueries({ queryKey: ["engine"] }), 1200); }, onError: (x) => toast(x.message, true) });
  const save = useMutation({ mutationFn: (auto: AllSettings["auto"]) => put<AllSettings["auto"]>("/settings/auto", auto), onSuccess: (d) => { qc.setQueryData(["settings"], (o: AllSettings) => ({ ...o, auto: d })); toast("Réglages enregistrés"); }, onError: (x) => toast(x.message, true) });
  const profile = useMutation({
    mutationFn: async (k: Profile) => { const s = qc.getQueryData<AllSettings>(["settings"])!; await put("/settings/risk", { ...s.risk, ...PROFILES[k].risk }); await put("/settings/auto", { ...s.auto, min_score: PROFILES[k].score }); return k; },
    onSuccess: (k) => toast(`Profil ${PROFILES[k].label.toLowerCase()} activé`), onError: (x) => toast(x.message, true), onSettled: () => { qc.invalidateQueries({ queryKey: ["settings"] }); qc.invalidateQueries({ queryKey: ["risk"] }); },
  });
  return (
    <Page title="Auto Trader">
      <Query q={e} rows={2}>{(d) => <div className="mb-8">
        <Perle size={290} energy={d.state === "running" ? 1 : d.ai_enabled ? 0.5 : 0.02} className="mx-auto -mt-6" />
        <p className="mx-auto mb-5 max-w-prose text-center text-brume">{d.ai_enabled ? "L'IA choisit les actifs, achète et vend seule avec votre capital virtuel. Chaque ordre passe par le Risk Manager." : "L'IA continue d'analyser les marchés, sans passer d'ordre. Vos stops et objectifs restent surveillés."}</p>
        {d.halted && <Notice kind="bad" action={<Link to="/risques" className="text-perle">Examiner</Link>}>Le coupe-circuit bloque tout nouvel achat.</Notice>}
        {d.data_suspended && <Notice kind="warn">Achats suspendus : {d.data_reason}. Reprise automatique dès que les données reviennent.</Notice>}
        <div className="mx-auto flex max-w-md flex-col gap-3"><Glissiere on={d.ai_enabled} busy={toggle.isPending} onChange={(v) => toggle.mutate(v)} />
          <Button className="min-h-13" disabled={d.state === "running"} busy={run.isPending} onClick={() => run.mutate()}>{d.state === "running" ? "Analyse en cours" : "Analyser maintenant"}</Button></div></div>}</Query>
      <div className="lg:grid lg:grid-cols-2 lg:gap-10">
        <div>
          <Section title="Positions de l'IA"><Query q={pf} rows={2}>{(p) => { const mine = p.positions.filter((x) => x.managed_by === "auto"); return <><Stats><Stat label="Investi par l'IA">{eur(mine.reduce((a, x) => a + x.value, 0))}</Stat><Stat label="Gains réalisés" tone={tone(p.stats.realized_auto)}>{eur(p.stats.realized_auto, true)}</Stat></Stats>{mine.length ? mine.map((x) => <PositionRow key={x.symbol} p={x} />) : <Empty>Aucune. L'IA n'achète que sur un signal récent, confirmé par le score et accepté par le Risk Manager. Plusieurs jours sans achat sont possibles.</Empty>}</>; }}</Query></Section>
          <Section title="Réglages"><Query q={st} rows={3}>{(s) => <>
            <p className="mb-1 mt-3 text-[14px] text-brume">Engagement de l'IA</p>
            <Segmented<Profile | ""> label="Engagement de l'IA" value={profileOf(s) ?? ""} onChange={(k) => k && !profile.isPending && profile.mutate(k)} options={(Object.keys(PROFILES) as Profile[]).map((k) => [k, PROFILES[k].label])} />
            <p className="mb-2 text-[13px] text-brume">{profileOf(s) ? PROFILES[profileOf(s)!].text : "Réglages personnalisés depuis la page Gestion des risques."} Ces limites s'appliquent aussi à vos ordres.</p>
            <p className="mb-1 mt-3 text-[14px] text-brume">Score minimal pour acheter</p>
            <Segmented label="Score minimal" value={String(s.auto.min_score)} onChange={(v) => save.mutate({ ...s.auto, min_score: Number(v) })} options={["50", "55", "60", "65", "70", "75"].concat(["50", "55", "60", "65", "70", "75"].includes(String(s.auto.min_score)) ? [] : [String(s.auto.min_score)]).map((x) => [x, x] as [string, string])} />
            <p className="mb-2 text-[13px] text-brume">Plus il est élevé, plus les achats sont rares et sélectifs.</p>
            {(["crypto", "stock", "etf", "forex", "commodity"] as Market[]).map((m) => <Toggle key={m} label={MARKETS[m]} checked={s.auto.markets.includes(m)} disabled={save.isPending || (s.auto.markets.length === 1 && s.auto.markets[0] === m)} onChange={(v) => save.mutate({ ...s.auto, markets: v ? [...s.auto.markets, m] : s.auto.markets.filter((x) => x !== m) })} />)}</>}</Query></Section>
        </div>
        <Section title="Dernières décisions" aside={<Link to="/direct" className="flex min-h-11 items-center text-[14px] text-perle">Voir en direct</Link>}><Query q={dec}>{(d) => d.length ? <>{d.map((x) => <DecisionRow key={x.id} d={x} />)}</> : <Empty>Aucun ordre proposé pour l'instant. Les refus apparaîtront aussi ici, avec leur motif.</Empty>}</Query></Section>
      </div>
    </Page>
  );
}
