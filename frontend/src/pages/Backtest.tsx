import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { api, post } from "../lib/api";
import { PARAMS, PROVIDERS, REGIMES, date, eur, num, pct, price, share, tone } from "./shared";
import type { Asset, LabResult, Metrics, Regime, StrategyInfo } from "../lib/types";
import { CompareChart, SERIES } from "../ui/charts";
import { Cadran } from "../ui/scenes";
import { Button, Failure, Field, Notice, Page, Query, Section, Segmented, cx } from "../ui/kit";
import { AssetPicker } from "./Charts";

const iso = (years: number) => { const d = new Date(); d.setMonth(d.getMonth() - years * 12); return d.toISOString().slice(0, 10); };
export default function BacktestPage() {
  const [params] = useSearchParams();
  const strategies = useQuery({ queryKey: ["strategies"], queryFn: () => api<StrategyInfo[]>("/strategies") });
  const [asset, setAsset] = useState<Pick<Asset, "symbol" | "name" | "market">>({ symbol: params.get("symbole") ?? "BTCUSDT", name: params.get("symbole") ?? "Bitcoin", market: "crypto" });
  const [picked, setPicked] = useState<string[]>([params.get("strategie") ?? "trend"]), [own, setOwn] = useState<Record<string, Record<string, string>>>({});
  const [start, setStart] = useState(iso(3)), [end, setEnd] = useState(iso(0)), [capital, setCapital] = useState("1000"), [interval, setBars] = useState("1d");
  const toNum = (s: string) => Number(s.replace(",", "."));
  const run = useMutation({ mutationFn: () => post<LabResult>("/backtests", { symbol: asset.symbol, interval, start: start || null, end: end || null, capital: toNum(capital), items: picked.map((k) => ({ strategy: k, params: Object.fromEntries(Object.entries(own[k] ?? {}).filter(([, v]) => v.trim()).map(([p, v]) => [p, toNum(v)])) })) }) });
  return (
    <Page title="Backtesting" scene={<Cadran spin={run.isPending} />}>
      <div className="lg:grid lg:grid-cols-[22rem_1fr] lg:gap-12">
        <form onSubmit={(e) => { e.preventDefault(); run.mutate(); }}>
          <p className="mb-3">Actif : <b className="font-medium">{asset.name}</b> <span className="text-brume">{asset.symbol}</span></p>
          <AssetPicker label="Changer d'actif" onPick={setAsset} />
          <div className="grid grid-cols-2 gap-3"><Field label="Début" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} /><Field label="Fin" type="date" value={end} min={start} onChange={(e) => setEnd(e.target.value)} /></div>
          <Segmented label="Période" value={start} onChange={(v) => { setStart(v); setEnd(iso(0)); }} options={[[iso(0.5), "6 mois"], [iso(1), "1 an"], [iso(3), "3 ans"], [iso(5), "5 ans"]]} />
          <Segmented label="Taille des bougies" value={interval} onChange={(v) => { setBars(v); if (v !== "1d") setStart(iso(v === "1h" ? 0.25 : 0.5)); }} options={[["1d", "Bougies 1 jour"], ["4h", "4 h"], ["1h", "1 h"]]} />
          <div className="mt-3"><Field label="Capital de départ" suffix="€" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></div>
          <Query q={strategies}>{(d) => <fieldset><legend className="mb-1 text-[14px] text-brume">Stratégies à comparer</legend>{d.map((s) => { const on = picked.includes(s.key); return <div key={s.key} className="filet border-b">
            <label className="flex min-h-12 items-center gap-3"><input type="checkbox" className="size-5 accent-perle" checked={on} onChange={() => setPicked(on ? picked.filter((x) => x !== s.key) : [...picked, s.key])} />{s.name}</label>
            {on && <details className="pb-3"><summary className="min-h-9 cursor-pointer text-[14px] text-perle">Modifier les réglages</summary><div className="grid grid-cols-2 gap-x-3 pt-2">{Object.entries(s.defaults).map(([p, v]) => <Field key={p} label={PARAMS[p] ?? p} inputMode="decimal" placeholder={num(v)} value={own[s.key]?.[p] ?? ""} onChange={(e) => setOwn({ ...own, [s.key]: { ...own[s.key], [p]: e.target.value } })} hint={`${num(s.bounds[p][0])} à ${num(s.bounds[p][1])}`} />)}</div></details>}</div>; })}</fieldset>}</Query>
          <Button type="submit" kind="main" className="mt-5 w-full" busy={run.isPending} disabled={!picked.length}>{picked.length ? "Lancer la simulation" : "Choisissez une stratégie"}</Button>
        </form>
        <div className="mt-8 lg:mt-0">{run.error && <Failure error={run.error} />}{run.data ? <Results d={run.data} /> : !run.error && <Past />}</div>
      </div>
    </Page>
  );
}
const ROWS: [string, (m: Metrics) => string, ((m: Metrics) => string)?][] = [
  ["Rendement total", (m) => pct(m.total_return), (m) => tone(m.total_return)], ["Rendement annualisé", (m) => pct(m.annual_return), (m) => tone(m.annual_return)], ["Drawdown maximal", (m) => pct(m.max_drawdown)], ["Taux de réussite", (m) => m.trades ? share(m.win_rate) : "–"],
  ["Profit factor", (m) => m.trades ? num(m.profit_factor) : "–"], ["Transactions", (m) => m.trades ? String(m.trades) : "–"], ["Résultat moyen par trade", (m) => m.trades ? pct(m.expectancy) : "–"], ["Frais estimés", (m) => eur(m.fees)], ["Ratio de Sharpe", (m) => num(m.sharpe)], ["Temps investi", (m) => share(m.exposure)]];
function Results({ d }: { d: LabResult }) {
  const lines = useMemo(() => [...d.results.map((r, i) => ({ name: r.name, points: r.equity, color: SERIES[i] })), { name: "Acheter et conserver", points: d.benchmark.equity, color: "#a79f99", dashed: true }], [d]);
  const [sel, setSel] = useState(d.results[0].strategy);
  const cur = d.results.find((r) => r.strategy === sel) ?? d.results[0];
  const later = d.requested_start && +new Date(d.start) - +new Date(d.requested_start) > 30 * 864e5;
  return <>
    <Section title={`${d.name}, du ${date(d.start)} au ${date(d.end)}`}>
      {later && <Notice>La simulation débute le {date(d.start)} : l'historique disponible ou l'initialisation des indicateurs ne permet pas de commencer plus tôt.</Notice>}
      <ul className="flex flex-wrap gap-x-4 gap-y-1 py-2 text-[13px]">{lines.map((l) => <li key={l.name} className="flex items-center gap-1.5"><i className={cx("w-4 border-t-2", "dashed" in l && "border-dashed")} style={{ borderColor: l.color }} />{l.name}</li>)}</ul>
      <CompareChart lines={lines} />
    </Section>
    <Section title="Comparaison"><div className="-mx-4 overflow-x-auto px-4"><table className="w-full min-w-max text-[14px]"><thead><tr className="text-left"><th className="sticky left-0 bg-nuit py-2 pr-4 font-normal text-brume">Mesure</th>{d.results.map((r) => <th key={r.strategy} className="px-3 text-right font-medium">{r.name}</th>)}<th className="pl-3 text-right font-normal text-brume">Acheter et conserver</th></tr></thead>
      <tbody>{ROWS.map(([l, f, t]) => <tr key={l} className="filet border-t"><th scope="row" className="sticky left-0 bg-nuit py-2 pr-4 text-left font-normal text-brume">{l}</th>{d.results.map((r) => <td key={r.strategy} className={cx("chiffre px-3 text-right", t?.(r.metrics))}>{f(r.metrics)}</td>)}<td className="chiffre pl-3 text-right text-brume">{f(d.benchmark.metrics)}</td></tr>)}</tbody></table></div></Section>
    <Section title="Fiabilité">{d.results.map((r) => <div key={r.strategy} className="filet border-b py-2.5 text-[14px]"><p>{r.name}</p><p className="text-brume">Avant le {date(r.stability.split)} : {r.stability.first.trades ? pct(r.stability.first.expectancy) : "aucun trade"}{r.stability.first.trades > 0 && " par trade"}. Après : {r.stability.second.trades ? pct(r.stability.second.expectancy) + " par trade" : "aucun trade"}.</p>{r.warnings.map((w) => <p key={w} className="text-ambre">{w}</p>)}</div>)}
      <p className="mt-3 text-[13px] text-brume">Signal à la clôture, exécution à l'ouverture suivante, frais de {num(d.fees.rate * 100)} % et slippage de {num(d.fees.slippage * 100)} % par ordre. Bougies de {d.interval === "1d" ? "1 jour" : d.interval.replace("h", " h")}, {PROVIDERS[d.provider]}. Un résultat passé ne garantit rien pour la suite.</p></Section>
    <Section title="Transactions simulées">{d.results.length > 1 && <Segmented label="Stratégie" value={cur.strategy} onChange={setSel} options={d.results.map((r) => [r.strategy, r.name])} />}
      {cur.trades.length ? [...cur.trades].reverse().slice(0, 40).map((t, i) => <div key={i} className="filet flex justify-between gap-3 border-b py-2 text-[14px]"><span>{date(t.entry_at)} au {date(t.exit_at)}<span className="block text-[13px] text-brume">{price(t.entry)} puis {price(t.exit)}, {REGIMES[t.regime as Regime]?.toLowerCase()}, sortie sur {t.reason}</span></span><span className={cx("chiffre", tone(t.ret))}>{pct(t.ret)}</span></div>) : <p className="py-3 text-brume">Aucune transaction sur cette période.</p>}</Section>
  </>;
}
function Past() {
  const q = useQuery({ queryKey: ["backtests"], queryFn: () => api<{ id: number; at: string; symbol: string; summary: { results: { name: string; metrics: Metrics }[]; benchmark: Metrics } }[]>("/backtests") });
  return <Section title="Simulations précédentes"><Query q={q} rows={3}>{(d) => d.length ? <>{d.map((b) => <div key={b.id} className="filet border-b py-2.5"><p>{b.symbol} <span className="text-[13px] text-brume">{date(b.at)}</span></p>{b.summary.results.map((r) => <p key={r.name} className="flex justify-between text-[14px]"><span className="text-brume">{r.name}</span><span className={cx("chiffre", tone(r.metrics.total_return))}>{pct(r.metrics.total_return)}</span></p>)}<p className="flex justify-between text-[14px] text-brume"><span>Acheter et conserver</span><span className="chiffre">{pct(b.summary.benchmark.total_return)}</span></p></div>)}</> : <p className="py-3 text-brume">Choisissez un actif et une ou plusieurs stratégies, puis lancez la simulation. Le résultat sera comparé à un simple achat conservé.</p>}</Query></Section>;
}
