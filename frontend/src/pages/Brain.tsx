import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "../lib/api";
import { MARKETS, NA, STRATS, ago, date, dateTime, eur, num, pct, share, tone } from "./shared";
import type { Market, Regime } from "../lib/types";
import { RGB, Strates } from "../ui/scenes";
import { Empty, Page, Query, Section, Stat, Stats, cx } from "../ui/kit";

interface PStats { resolved: number; waiting: number; accuracy: number | null; average_return: number | null; brier: number | null; brier_reference: number | null }
interface Model { id: number; grp: string; group_name: string; version: number; algo: string; status: string; note: string; metrics: Record<string, number | null>; base_rate: number; horizon: number; created_at: string; train_end: string; activated_at: string | null }
interface Overview { models: Model[]; regimes: Record<Market, Partial<Record<Regime, number>>>; regime_names: Record<Regime, string>; predictions: { ensemble: PStats; model: PStats }; learning: { last_run: string | null; status: string | null }; counts: { analyses: number; decisions: number; assets: number } }
interface Pred { id: number; symbol: string; name: string; source: string; at: string; horizon: number; interval: string; predicted_up: boolean; prob: number | null; resolved_at: string | null; outcome_up: boolean | null; outcome_return: number | null }
interface Agg { key: string; trades: number; pnl: number; wins: number }
const RC: Record<Regime, string> = { bull: "#74e2b4", range: "#a79f99", bear: "#ff8271", stress: "#f0c987" };
const ORDER: Regime[] = ["bull", "range", "bear", "stress"];

export default function Brain() {
  const q = useQuery({ queryKey: ["brain"], queryFn: () => api<Overview>("/brain"), refetchInterval: 60_000 });
  const p = useQuery({ queryKey: ["predictions"], queryFn: () => api<Pred[]>("/brain/predictions?limit=30") });
  const m = useQuery({ queryKey: ["bymarket"], queryFn: () => api<{ market: Agg[]; strategy: Agg[]; regime: Agg[] }>("/brain/markets") });
  return (
    <Page title="Brain" scene={<Strates parts={ORDER.map((r) => ({ v: Object.values(q.data?.regimes ?? {}).reduce((a, m) => a + (m[r] ?? 0), 0), c: { bull: RGB.gain, range: RGB.clair, bear: RGB.perte, stress: RGB.or }[r] }))} />}>
      <Query q={q}>{(d) => <>
        <Stats className="mb-6"><Stat label="Actifs suivis">{num(d.counts.assets, 0)}</Stat><Stat label="Analyses en mémoire">{num(d.counts.analyses, 0)}</Stat><Stat label="Décisions en mémoire">{num(d.counts.decisions, 0)}</Stat><Stat label="Dernier apprentissage">{d.learning.last_run ? ago(d.learning.last_run) : "Jamais"}</Stat></Stats>
        <div className="lg:grid lg:grid-cols-2 lg:gap-10"><div>
          <Section title="État des marchés">{Object.keys(d.regimes).length ? <>{(Object.entries(d.regimes) as [Market, Partial<Record<Regime, number>>][]).map(([k, r]) => { const total = Object.values(r).reduce((a, b) => a + b, 0); return <div key={k} className="py-2.5"><div className="mb-1 flex justify-between text-[14px]"><span>{MARKETS[k]}</span><span className="chiffre text-brume">{total} analysés</span></div><div className="flex h-2.5 gap-0.5 overflow-hidden rounded" role="img" aria-label={ORDER.map((x) => `${d.regime_names[x]} ${r[x] ?? 0}`).join(", ")}>{ORDER.map((x) => r[x] ? <span key={x} style={{ width: `${(r[x]! / total) * 100}%`, background: RC[x] }} /> : null)}</div></div>; })}
            <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-brume">{ORDER.map((x) => <li key={x} className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm" style={{ background: RC[x] }} />{d.regime_names[x]}</li>)}</ul></> : <Empty>Les régimes s'affichent après le premier cycle d'analyse.</Empty>}</Section>
          <Section title="Qualité des prédictions">
            <PredStats title="Avis d'achat de l'IA" s={d.predictions.ensemble} /><PredStats title="Modèle prédictif" s={d.predictions.model} />
          </Section></div>
          <Section title="Modèles entraînés">{d.models.length ? d.models.map((x) => <div key={x.id} className="filet border-b py-3"><div className="flex justify-between gap-3"><span>Modèle {x.version}, {x.algo}</span><span className={x.status === "active" ? "text-emeraude" : x.status === "rejected" ? "text-corail" : "text-brume"}>{{ active: "Actif", rejected: "Refusé", retired: "Remplacé" }[x.status]}</span></div><p className="text-[13px] text-brume">{x.group_name}, {date(x.created_at)}. {x.note.charAt(0).toUpperCase() + x.note.slice(1).replace(/\.$/, "")}.</p><p className="chiffre mt-1 text-[13px] text-brume">Classement (AUC) {num(x.metrics.auc, 3)}, gain sur la référence {num((x.metrics.gain ?? 0) * 1000, 2)} ‰, {num(x.metrics.samples, 0)} exemples de contrôle</p></div>)
            : <Empty>Aucune séance d'apprentissage n'a encore eu lieu. Elle est hebdomadaire et tourne sur GitHub Actions. D'ici là, les scores reposent sur les stratégies seules.</Empty>}</Section></div></>}</Query>
      <Section title="Performances réelles"><Query q={m} rows={2}>{(d) => d.market.length ? <div className="grid gap-x-10 sm:grid-cols-2"><AggList title="Par marché" rows={d.market.map((x) => ({ ...x, key: MARKETS[x.key as Market] ?? x.key }))} /><AggList title="Par stratégie" rows={d.strategy.map((x) => ({ ...x, key: x.key ? STRATS[x.key] : "Ordres manuels" }))} /></div> : <Empty>Ces résultats se rempliront à partir des premières ventes.</Empty>}</Query></Section>
      <Section title="Prédictions récentes" aside={<Link to="/lecons" className="flex min-h-11 items-center text-[14px] text-perle">Leçons</Link>}><Query q={p}>{(d) => d.length ? <>{d.map((x) => <Link to={`/actif/${encodeURIComponent(x.symbol)}`} key={x.id} className="filet flex min-h-14 items-center justify-between gap-3 border-b py-2"><span className="min-w-0"><span className="block truncate">{x.name}</span><span className="text-[13px] text-brume">{x.predicted_up ? "Hausse" : "Baisse"} prévue{x.prob != null && ` (${share(x.prob)})`}, {dateTime(x.at)}, {x.horizon} bougies de {x.interval === "4h" ? "4 h" : "1 jour"}</span></span><span className={cx("chiffre shrink-0 text-right", x.resolved_at ? (x.predicted_up === x.outcome_up ? "text-emeraude" : "text-corail") : "text-brume")}>{x.resolved_at ? <>{x.predicted_up === x.outcome_up ? "Juste" : "Faux"}<span className="block text-[13px]">{pct(x.outcome_return)}</span></> : "En attente"}</span></Link>)}</> : <Empty>Une prédiction est enregistrée à chaque avis d'achat, puis vérifiée à son échéance.</Empty>}</Query></Section>
    </Page>
  );
}
function PredStats({ title, s }: { title: string; s: PStats }) {
  return <div className="filet border-b py-3 last:border-0"><p>{title}</p>{s.resolved ? <><Stats className="py-2"><Stat label="Justes">{share(s.accuracy)}</Stat><Stat label="Vérifiées">{s.resolved}</Stat><Stat label="Résultat moyen net" tone={tone(s.average_return)}>{pct(s.average_return)}</Stat></Stats>{s.brier != null && <p className="text-[13px] text-brume">Erreur de probabilité {num(s.brier, 3)}, contre {num(s.brier_reference, 3)} pour une simple moyenne historique (plus bas est mieux).</p>}{s.resolved < 30 && <p className="text-[13px] text-ambre">Moins de 30 prédictions vérifiées : ces chiffres ne sont pas encore fiables.</p>}</> : <p className="text-[13px] text-brume">{s.waiting ? `${s.waiting} en attente de vérification.` : `Aucune pour l'instant (${NA}).`}</p>}</div>;
}
const AggList = ({ title, rows }: { title: string; rows: Agg[] }) => <div className="py-2"><h3 className="text-[14px] text-brume">{title}</h3>{rows.map((r) => <div key={r.key} className="filet flex justify-between border-b py-2"><span>{r.key}<span className="block text-[13px] text-brume">{r.trades} vente{r.trades > 1 && "s"}, {share(r.wins / r.trades)} gagnantes</span></span><span className={cx("chiffre", tone(r.pnl))}>{eur(r.pnl, true)}</span></div>)}</div>;
