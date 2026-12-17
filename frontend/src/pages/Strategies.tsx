import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, post } from "../lib/api";
import { PARAMS, date, eur, num, pct, share, tone } from "./shared";
import type { StrategyInfo } from "../lib/types";
import { Principe } from "../ui/scenes";
import { Button, Empty, Notice, Page, Query, Section, Segmented, Sheet, Stat, Stats, cx, useToast } from "../ui/kit";

const quality = (q: number, n: number) => !n ? ["Pas encore mesurée", "text-brume"] : q > 0.62 ? ["Gagnante", "text-emeraude"] : q < 0.42 ? ["Perdante", "text-corail"] : ["Non concluante", "text-ambre"];
export default function Strategies() {
  const q = useQuery({ queryKey: ["strategies"], queryFn: () => api<StrategyInfo[]>("/strategies") });
  const [grp, setGrp] = useState("classic"), [open, setOpen] = useState<StrategyInfo | null>(null);
  return (
    <Page title="Stratégies">
      <p className="mb-3 max-w-prose text-brume">Résultats mesurés sur la partie la plus récente de l'historique, jamais utilisée pour choisir les réglages, frais compris.</p>
      <Segmented label="Famille de marché" value={grp} onChange={setGrp} options={[["classic", "Actions, ETF, devises, matières premières"], ["crypto", "Crypto"]]} />
      <Query q={q}>{(d) => <>{d.map((s) => {
        const g = s.groups.find((x) => x.grp === grp)!, all = g.stats.find((x) => x.regime === "all"), [label, c] = quality(g.quality, all?.trades ?? 0);
        const best = g.stats.filter((x) => x.regime !== "all" && x.trades >= 10).sort((a, b) => b.expectancy - a.expectancy)[0];
        return <Section key={s.key} title={s.name} className="mt-6" aside={<span className={cx("text-[14px]", c)}>{label}</span>}>
          <div className="flex flex-col gap-x-8 py-3 sm:flex-row sm:items-center"><Principe k={s.key} /><p className="text-[14px] text-brume">{s.description}</p></div>
          {all?.trades ? <><Stats><Stat label="Résultat moyen par trade" tone={tone(all.expectancy)}>{pct(all.expectancy)}</Stat><Stat label="Taux de réussite">{share(all.win_rate)}</Stat><Stat label="Profit factor">{num(all.profit_factor)}</Stat><Stat label="Trades mesurés">{all.trades}</Stat></Stats>
            <p className="text-[14px]">Écart avec la simple détention : <span className={cx("chiffre", tone(all.excess))}>{pct(all.excess)}</span> par trade{(all.excess_t ?? 0) < 1.64 && <span className="text-brume">, avantage non démontré</span>}.</p>
            {best && best.expectancy > 0 && <p className="text-[14px]">Meilleures conditions : {best.regime_name.toLowerCase()}, {pct(best.expectancy)} par trade sur {best.trades} trades.</p>}</> : <p className="py-2 text-[14px] text-brume">Les mesures arriveront avec la première séance d'apprentissage.</p>}
          {s.live && <p className="mt-1 text-[14px]">Dans votre portefeuille : {s.live.trades} vente{s.live.trades > 1 && "s"}, <span className={tone(s.live.pnl)}>{eur(s.live.pnl, true)}</span></p>}
          <div className="mt-1 flex gap-5"><button type="button" className="min-h-11 text-perle" onClick={() => setOpen(s)}>Version {g.version} et réglages</button><Link to={`/backtest?strategie=${s.key}`} className="flex min-h-11 items-center text-perle">Tester</Link></div>
        </Section>; })}</>}</Query>
      {open && <Versions s={open} grp={grp} onClose={() => setOpen(null)} />}
    </Page>
  );
}
interface V { id: number; grp: string; version: number; params: Record<string, number>; status: string; note: string; created_at: string; metrics: { test?: { trades: number; expectancy: number } } }
function Versions({ s, grp, onClose }: { s: StrategyInfo; grp: string; onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const g = s.groups.find((x) => x.grp === grp)!;
  const q = useQuery({ queryKey: ["versions", s.key], queryFn: () => api<V[]>(`/strategies/${s.key}/versions`) });
  const back = useMutation({ mutationFn: (id: number) => post(`/strategies/versions/${id}/activate`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["strategies"] }); toast("Version réactivée"); onClose(); } });
  return <Sheet title={s.name} onClose={onClose}>
    <h3 className="text-[14px] text-brume">Réglages actifs</h3><dl className="mb-5">{Object.entries(g.params).map(([k, v]) => <div key={k} className="filet flex justify-between border-b py-2 text-[14px]"><dt>{PARAMS[k] ?? k}</dt><dd className="chiffre">{num(v)}</dd></div>)}</dl>
    {g.stats.length > 1 && <><h3 className="text-[14px] text-brume">Selon l'état du marché</h3><table className="mb-5 w-full text-[14px]"><thead className="text-left text-[13px] text-brume"><tr><th className="py-1.5 font-normal">Régime</th><th className="text-right font-normal">Trades</th><th className="text-right font-normal">Par trade</th><th className="text-right font-normal">Réussite</th></tr></thead><tbody className="chiffre">{g.stats.map((x) => <tr key={x.regime} className="filet border-t"><td className="py-2 font-sans">{x.regime_name}</td><td className="text-right">{x.trades}</td><td className={cx("text-right", tone(x.expectancy))}>{pct(x.expectancy)}</td><td className="text-right">{share(x.win_rate)}</td></tr>)}</tbody></table></>}
    <h3 className="text-[14px] text-brume">Historique des versions</h3>{back.error && <Notice kind="bad">{back.error.message}</Notice>}
    <Query q={q} rows={2}>{(d) => { const mine = d.filter((v) => v.grp === grp); return mine.length ? <>{mine.map((v) => <div key={v.id} className="filet border-b py-2.5 text-[14px]"><div className="flex justify-between"><span>Version {v.version}, {date(v.created_at)}</span><span className={v.status === "active" ? "text-emeraude" : v.status === "rejected" ? "text-corail" : "text-brume"}>{{ active: "Active", rejected: "Refusée", retired: "Remplacée" }[v.status]}</span></div><p className="text-[13px] text-brume">{v.note.charAt(0).toUpperCase() + v.note.slice(1)}</p>{v.status === "retired" && <Button kind="text" busy={back.isPending} onClick={() => back.mutate(v.id)}>Revenir à cette version</Button>}</div>)}</> : <Empty>Aucune autre version.</Empty>; }}</Query>
  </Sheet>;
}
