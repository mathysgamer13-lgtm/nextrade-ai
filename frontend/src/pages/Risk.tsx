import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, post, put } from "../lib/api";
import { MARKETS, dateTime, num, pct, share } from "../lib/format";
import type { Engine, Market, RiskLimits } from "../lib/types";
import { Bar } from "../ui/motion";
import { Anneaux, type Ring } from "../ui/scenes";
import { Button, Empty, Field, Notice, Page, Query, Section, Sheet, useToast } from "../ui/kit";

interface RiskData { limits: RiskLimits; usage: { exposure: number; positions: number; largest: number; day_return: number; drawdown: number; loss_at_stop: number; unprotected: string[]; markets: Partial<Record<Market, number>> }; engine: Engine; correlation: { symbols: string[]; matrix: (number | null)[][]; missing: string[] } }
const GROUPS: [string, [string, string, "%" | "€" | "" | "min" | "× vol.", string][]][] = [
  ["Par position", [["risk_per_trade", "Perte maximale au stop", "%", "Part du capital perdue si le stop est touché"], ["max_position", "Taille maximale", "%", "Part du capital sur un seul actif"], ["min_order_eur", "Ordre minimal", "€", ""]]],
  ["Ensemble du portefeuille", [["max_exposure", "Exposition maximale", "%", "Part du capital investie en même temps"], ["max_positions", "Positions simultanées", "", ""], ["max_correlation", "Corrélation maximale", "", "Entre 0,3 et 1. Au-delà, l'achat est refusé"], ["max_daily_loss", "Perte maximale par jour", "%", "Bloque les achats jusqu'au lendemain"], ["max_drawdown", "Perte maximale totale", "%", "Déclenche le coupe-circuit"]]],
  ["Marché et exécution", [["min_turnover_eur", "Volume quotidien minimal", "€", "Écarte les actifs trop peu échangés"], ["max_turnover_share", "Part maximale du volume", "%", ""], ["max_fee_ratio", "Frais aller-retour maximaux", "%", ""], ["max_price_gap_atr", "Écart de prix anormal", "× vol.", "Au-delà, le prix est jugé suspect"], ["repeat_cooldown_minutes", "Délai entre deux ordres de l'IA sur un actif", "min", ""], ["max_trades_per_day", "Ordres par jour", "", ""]]]];

const rings = ({ usage: u, limits: l }: RiskData): Ring[] => [{ label: "Capital investi", value: u.exposure / l.max_exposure, text: share(u.exposure) }, { label: "Perte du jour", value: Math.max(0, -u.day_return / l.max_daily_loss), text: pct(u.day_return) }, { label: "Recul total", value: Math.max(0, -u.drawdown / l.max_drawdown), text: pct(u.drawdown) }];
function Gauge({ label, value, max, text }: { label: string; value: number; max: number; text: string }) {
  const r = Math.min(1, Math.max(0, value / max));
  return <div className="py-2.5"><div className="mb-1 flex justify-between text-[14px]"><span>{label}</span><span className="chiffre text-brume">{text}</span></div><div role="meter" aria-label={label} aria-valuenow={Math.round(r * 100)} aria-valuemin={0} aria-valuemax={100}><Bar value={r} className={r > 0.9 ? "bg-corail" : r > 0.7 ? "bg-ambre" : "nacre"} /></div></div>;
}
export default function Risk() {
  const qc = useQueryClient(), toast = useToast();
  const q = useQuery({ queryKey: ["risk"], queryFn: () => api<RiskData>("/risk"), refetchInterval: 60_000 });
  const [edit, setEdit] = useState(false);
  const rearm = useMutation({ mutationFn: () => post<Engine>("/engine/rearm"), onSuccess: (d) => { qc.setQueryData(["engine"], d); qc.invalidateQueries({ queryKey: ["risk"] }); toast("Coupe-circuit réarmé"); }, onError: (e) => toast(e.message, true) });
  return (
    <Page title="Risques" aside={<button type="button" className="min-h-11 text-perle" onClick={() => setEdit(true)} disabled={!q.data}>Modifier les limites</button>}>
      <Query q={q}>{(d) => { const u = d.usage, l = d.limits; return <>
        <div className="mb-7 flex flex-wrap items-center gap-x-8 gap-y-4"><Anneaux rings={rings(d)} /><ul className="min-w-44 flex-1 space-y-3">{rings(d).map((r) => <li key={r.label}><span className="block text-[14px] text-brume">{r.label}</span><span className="chiffre text-[22px] font-semibold leading-tight">{share(Math.max(0, r.value))}</span><span className="text-[13px] text-brume"> de la limite</span></li>)}</ul></div>
        {d.engine.halted ? <Notice kind="bad" action={<Button busy={rearm.isPending} onClick={() => rearm.mutate()}>Réarmer</Button>}><b className="font-medium">Coupe-circuit déclenché le {dateTime(d.engine.halted_at)}</b><br />{d.engine.halt_reason}. Réarmer mesure désormais la perte à partir de la valeur actuelle.</Notice> : <p className="mb-5 text-brume">Coupe-circuit armé. Il bloquera tout achat si la perte atteint {share(l.max_drawdown)}.</p>}
        {u.unprotected.length > 0 && <Notice kind="warn" action={<Link to="/portefeuille" className="text-perle">Ajouter</Link>}>Sans stop : {u.unprotected.join(", ")}. La perte sur ces positions n'est pas limitée.</Notice>}
        <div className="lg:grid lg:grid-cols-2 lg:gap-10"><Section title="Utilisation des limites">
          <Gauge label="Capital investi" value={u.exposure} max={l.max_exposure} text={`${share(u.exposure)} sur ${share(l.max_exposure)}`} /><Gauge label="Positions ouvertes" value={u.positions} max={l.max_positions} text={`${u.positions} sur ${l.max_positions}`} />
          <Gauge label="Plus grosse position" value={u.largest} max={l.max_position} text={`${share(u.largest)} sur ${share(l.max_position)}`} /><Gauge label="Perte du jour" value={-u.day_return} max={l.max_daily_loss} text={`${pct(Math.min(0, u.day_return))} sur ${share(l.max_daily_loss)}`} />
          <Gauge label="Recul depuis le plus haut" value={-u.drawdown} max={l.max_drawdown} text={`${pct(u.drawdown)} sur ${share(l.max_drawdown)}`} /><p className="mt-2 text-[14px] text-brume">Si tous les stops étaient touchés : {pct(-u.loss_at_stop)} du capital.</p>
        </Section><div>
          <Section title="Répartition par marché">{Object.keys(u.markets).length ? Object.entries(u.markets).map(([k, v]) => <div key={k} className="filet flex justify-between border-b py-2.5"><span>{MARKETS[k as Market]}</span><span className="chiffre">{share(v)}</span></div>) : <Empty>Aucune position ouverte.</Empty>}</Section>
          <Section title="Corrélations entre positions">{d.correlation.symbols.length > 1 ? <div className="-mx-4 overflow-x-auto px-4"><table className="chiffre text-center text-[13px]"><thead><tr><th />{d.correlation.symbols.map((s) => <th key={s} className="px-1.5 pb-1 font-normal text-brume">{s}</th>)}</tr></thead><tbody>{d.correlation.matrix.map((r, i) => <tr key={i}><th scope="row" className="pr-2 text-right font-normal text-brume">{d.correlation.symbols[i]}</th>{r.map((c, j) => <td key={j} className="min-w-12 border border-nuit py-2" style={{ background: i === j ? "#211e1d" : c == null ? undefined : c > 0 ? `rgba(255,130,113,${c * 0.75})` : `rgba(116,226,180,${-c * 0.75})` }}>{c == null ? "n. d." : num(c)}</td>)}</tr>)}</tbody></table><p className="mt-2 text-[13px] text-brume">Proche de 1 : les actifs chutent ensemble, le risque s'additionne.</p></div> : <Empty>Il faut au moins deux positions pour mesurer une corrélation.</Empty>}{d.correlation.missing.length > 0 && <p className="text-[13px] text-ambre">Historique indisponible : {d.correlation.missing.join(", ")}</p>}</Section>
        </div></div>
        {edit && <Limits l={l} onClose={() => setEdit(false)} />}</>; }}</Query>
    </Page>
  );
}
function Limits({ l, onClose }: { l: RiskLimits; onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const [v, set] = useState(() => Object.fromEntries(GROUPS.flatMap(([, f]) => f.map(([k, , u]) => [k, String(Number((l[k] * (u === "%" ? 100 : 1)).toPrecision(8))).replace(".", ",")]))));
  const save = useMutation({ mutationFn: () => put("/settings/risk", { ...l, ...Object.fromEntries(GROUPS.flatMap(([, f]) => f.map(([k, , u]) => [k, Number((Number(v[k].replace(",", ".")) / (u === "%" ? 100 : 1)).toPrecision(8))]))) }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["risk"] }); qc.invalidateQueries({ queryKey: ["settings"] }); toast("Limites enregistrées"); onClose(); } });
  return <Sheet title="Limites de risque" onClose={onClose}><p className="mb-4 text-[14px] text-brume">Elles s'appliquent à l'IA comme à vos ordres.</p>{GROUPS.map(([g, f]) => <fieldset key={g} className="mb-3"><legend className="mb-2 font-medium">{g}</legend>{f.map(([k, label, u, hint]) => <Field key={k} label={label} suffix={u} hint={hint} inputMode="decimal" value={v[k]} onChange={(e) => set({ ...v, [k]: e.target.value })} />)}</fieldset>)}
    {save.error && <Notice kind="bad">{save.error.message}</Notice>}<Button kind="main" className="w-full" busy={save.isPending} onClick={() => save.mutate()}>Enregistrer les limites</Button></Sheet>;
}
