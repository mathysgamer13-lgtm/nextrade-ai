import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, sym } from "../lib/api";
import { dateTime, duration, eur, num, pct, share } from "../lib/format";
import { Empty, Page, Query, Section, Segmented, cx, tone } from "../ui/kit";
import { Bar } from "../ui/motion";
import { Balance } from "../ui/scenes";

interface Strat { strategy: string; name: string; grp: string; group_name: string; n: number; days: number; mean: number | null; wins: number | null; adj: number; paused: boolean }
interface Lesson { id: number; at: string; symbol: string; strategy_name: string; won: boolean; pnl_eur: number; ret: number; best: number | null; worst: number | null; hours: number; title: string; detail: string; action: string; after: number | null; pending: boolean }
interface Data { experience: { strategies: Strat[]; signals: number; trades: number; accounts?: number; all_lessons?: number }; causes: { tag: string; label: string; won: boolean; count: number; pnl: number }[]; items: Lesson[] }

export default function Lecons() {
  const q = useQuery({ queryKey: ["lessons"], queryFn: () => api<Data>("/lessons?limit=60"), refetchInterval: 120_000 });
  const [grp, setGrp] = useState("crypto"), [only, setOnly] = useState<"all" | "won" | "lost">("all");
  const sum = (w: boolean) => Math.abs((q.data?.causes ?? []).filter((c) => c.won === w).reduce((a, c) => a + c.pnl, 0)), count = (w: boolean) => (q.data?.causes ?? []).filter((c) => c.won === w).reduce((a, c) => a + c.count, 0);
  return (
    <Page title="Ce que l'IA apprend" scene={<Balance won={sum(true)} lost={sum(false)} nWon={count(true)} nLost={count(false)} />} aside={<Link to="/journal" className="flex min-h-11 items-center text-perle">Journal</Link>}>
      <Query q={q}>{(d) => {
        const rows = d.experience.strategies.filter((x) => x.grp === grp), items = d.items.filter((x) => only === "all" || x.won === (only === "won")), top = Math.max(1, ...d.causes.map((c) => c.count));
        return <div className="lg:grid lg:grid-cols-2 lg:gap-12"><div>
          <Section title="Confiance dans ses stratégies">
            <p className="max-w-prose py-3 text-[14px] text-brume">Chaque signal est suivi jusqu'à son résultat, même s'il n'a pas été acheté. {d.experience.signals + d.experience.trades ? `${num(d.experience.signals + d.experience.trades, 0)} résultats connus, dont ${num(d.experience.trades, 0)} achats réels${(d.experience.accounts ?? 0) > 1 ? `, venant de ${d.experience.accounts} comptes : ce que l'IA apprend avec l'un sert à tous` : ""}.` : "Les premiers résultats arrivent deux jours après les premiers signaux crypto, deux semaines après pour les actions."}</p>
            <Segmented label="Marché" value={grp} onChange={setGrp} options={[["crypto", "Crypto"], ["classic", "Actions, ETF, devises"]]} />
            <ul className="mt-2">{rows.map((x) => <li key={x.strategy} className="filet border-b py-3">
              <div className="flex items-baseline justify-between gap-3"><span>{x.name}</span><span className={cx("chiffre", x.paused ? "text-corail" : x.n ? tone(Math.round(x.adj * 1000)) : "text-brume")}>{x.paused ? "En pause" : x.n ? `${x.adj >= 0 ? "+" : "−"}${num(Math.abs(x.adj * 100), 1)} pts` : "Pas de recul"}</span></div>
              <div className="my-2 grid grid-cols-2 gap-px" role="img" aria-label={`Confiance modifiée de ${num(x.adj * 100, 1)} points`}><div className="rotate-180"><Bar value={x.adj < 0 ? -x.adj / 0.2 : 0} className="bg-corail" /></div><Bar value={x.adj > 0 ? x.adj / 0.2 : 0} className="bg-emeraude" /></div>
              <p className="chiffre text-[13px] text-brume">{x.n ? `${x.n} signaux sur ${x.days} jour${x.days > 1 ? "s" : ""}, ${share(x.wins)} gagnants, ${pct(x.mean)} en moyenne` : "Aucun signal arrivé à son terme"}</p></li>)}</ul>
            <p className="mt-3 max-w-prose text-[13px] text-brume">Entre −20 et +20 points. Cette confiance modifie le score et le montant investi. Une stratégie qui perd nettement pendant au moins huit jours distincts est mise en pause. Ses réglages, eux, ne changent qu'après un test sur l'historique.</p>
          </Section>
          <Section title="Pourquoi elle gagne, pourquoi elle perd">{d.causes.length ? <ul>{d.causes.map((c) => <li key={c.tag + c.won} className="filet border-b py-3"><div className="flex justify-between gap-3"><span>{c.label}</span><span className={cx("chiffre shrink-0", tone(c.pnl))}>{eur(c.pnl, true)}</span></div><div className="my-1.5"><Bar value={c.count / top} className={c.won ? "bg-emeraude" : "bg-corail"} /></div><p className="text-[13px] text-brume">{c.count} vente{c.count > 1 && "s"}</p></li>)}</ul> : <Empty>Le bilan des causes se remplit à partir de la première vente de l'IA.</Empty>}</Section>
        </div>
          <Section title="Leçons">{d.items.length ? <><Segmented label="Résultat" value={only} onChange={setOnly} options={[["all", "Toutes"], ["won", "Gains"], ["lost", "Pertes"]]} />{items.length ? items.map((x) => <Card key={x.id} x={x} />) : <Empty>Aucune leçon de ce type.</Empty>}</>
            : <Empty>Aucune position de l'IA n'a encore été vendue. À chaque vente, elle notera ici ce qui a marché ou non, et ce qu'elle change ensuite.</Empty>}</Section></div>;
      }}</Query>
    </Page>
  );
}
function Card({ x }: { x: Lesson }) {
  return (
    <article className="filet border-b py-4">
      <div className="flex items-baseline justify-between gap-3"><h3 className="font-medium"><Link to={`/actif/${sym(x.symbol)}`}>{x.title}</Link></h3><span className={cx("chiffre shrink-0 font-medium", tone(x.pnl_eur))}>{eur(x.pnl_eur, true)}</span></div>
      {x.best != null && x.worst != null && <Path x={x} />}
      <p className="text-[14px] text-brume">{x.detail}</p>
      {x.action && <p className="mt-1.5 text-[14px]">{x.action}</p>}
      <p className="mt-1 text-[13px] text-brume">{dateTime(x.at)}, après {duration(x.hours * 3600)}{x.pending && ". Second regard à venir"}</p>
    </article>
  );
}
/** Trajet du cours pendant la détention : plus bas, achat, vente, plus haut. */
function Path({ x }: { x: Lesson }) {
  const lo = Math.min(x.worst!, x.ret, 0), hi = Math.max(x.best!, x.ret, 0), w = hi - lo || 1, at = (v: number) => 4 + ((v - lo) / w) * 292, c = x.won ? "#74e2b4" : "#ff8271";
  return (
    <svg viewBox="0 0 300 40" className="my-2 w-full max-w-md" role="img" aria-label={`Au pire ${pct(x.worst)}, au mieux ${pct(x.best)}, vendu à ${pct(x.ret)}`}>
      <line x1={at(lo)} x2={at(hi)} y1="14" y2="14" stroke="#302c2a" strokeWidth="6" strokeLinecap="round" /><line x1={at(0)} x2={at(x.ret)} y1="14" y2="14" stroke={c} strokeWidth="6" strokeLinecap="round" />
      <line x1={at(0)} x2={at(0)} y1="5" y2="23" stroke="#f6f1eb" strokeWidth="2" /><circle cx={at(x.ret)} cy="14" r="6" fill={c} stroke="#080707" strokeWidth="2" />
      <g fill="#a79f99" fontSize="11"><text x="2" y="37">{pct(lo)}</text><text x="298" y="37" textAnchor="end">{pct(hi)}</text></g>
    </svg>
  );
}
