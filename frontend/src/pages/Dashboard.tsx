import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { eur, pct } from "../lib/format";
import type { Asset, Point, Portfolio } from "../lib/types";
import { isInstalled, isIOS } from "../lib/push";
import { useEngine } from "../app";
import { EquityArea } from "../ui/charts";
import { PositionRow } from "./Portfolio";
import { AssetRow, Empty, Notice, Query, Section, Segmented, Skeleton, Stat, cx, tone } from "../ui/kit";

export default function Dashboard() {
  const [days, setDays] = useState("30");
  const pf = useQuery({ queryKey: ["portfolio"], queryFn: () => api<Portfolio>("/portfolio"), refetchInterval: 30_000 });
  const eq = useQuery({ queryKey: ["equity", days], queryFn: () => api<Point[]>(`/portfolio/equity?days=${days}`), refetchInterval: 120_000 });
  const opp = useQuery({ queryKey: ["opportunities"], queryFn: () => api<{ items: Asset[] }>("/opportunities?limit=8"), refetchInterval: 60_000 });
  const engine = useEngine().data;
  const [tip, setTip] = useState(() => { try { return isIOS && !isInstalled && !localStorage.getItem("nt-tip"); } catch { return false; } });
  const hide = () => { try { localStorage.setItem("nt-tip", "1"); } catch { /* sans conséquence */ } setTip(false); };
  return (
    <div className="mx-auto max-w-6xl pb-10">
      <h1 className="sr-only">Accueil</h1>
      <div className="px-4 pt-5 lg:px-8">
        {tip && <Notice action={<button type="button" className="text-emeraude" onClick={hide}>Compris</button>}>Pour installer l'application : touchez Partager dans Safari, puis « Sur l'écran d'accueil ».</Notice>}
        {engine?.halted && <Notice kind="bad" action={<Link to="/risques" className="text-emeraude">Examiner</Link>}>Coupe-circuit déclenché : {engine.halt_reason}. Aucun nouvel achat avant votre accord.</Notice>}
      </div>
      <Query q={pf} rows={4}>{(p) => (
        <>
          <div className="px-4 lg:px-8">
            <p className="text-brume">Capital virtuel</p>
            <p className="chiffre text-[46px] font-semibold leading-none tracking-tight">{eur(p.equity)}</p>
            <p className="chiffre mt-2 text-[17px]"><span className={tone(p.day_change)}>{eur(p.day_change, true)} aujourd'hui</span><span className="text-brume"> et </span><span className={tone(p.total_return)}>{pct(p.total_return)} depuis le départ</span></p>
          </div>
          <div className="mt-3">
            {eq.data && eq.data.length > 1 ? <EquityArea points={eq.data} reference={p.initial} /> : eq.isPending ? <Skeleton rows={1} h="h-52" /> : <div className="px-4 lg:px-8"><Empty>La courbe du capital se trace à partir du deuxième relevé du moteur, environ un quart d'heure après sa mise en route.</Empty></div>}
          </div>
          <div className="px-4 lg:px-8">
            <Segmented label="Période" value={days} onChange={setDays} options={[["1", "1 jour"], ["7", "7 jours"], ["30", "1 mois"], ["365", "1 an"], ["3650", "Tout"]]} />
            <dl className="filet mb-8 mt-2 grid grid-cols-3 gap-4 border-y py-3.5"><Stat label="Disponible">{eur(p.cash)}</Stat><Stat label="Investi">{eur(p.exposure)}</Stat><Stat label="Plus-value latente" tone={tone(p.unrealized)}>{eur(p.unrealized, true)}</Stat></dl>
            <div className="lg:grid lg:grid-cols-2 lg:gap-10">
              <Section title="Positions" aside={<Link to="/portefeuille" className="flex min-h-11 items-center text-[14px] text-emeraude">Tout voir</Link>}>
                {p.positions.length ? p.positions.slice(0, 6).map((x) => <PositionRow key={x.symbol} p={x} />) : <Empty action={<Link to="/auto" className={cx("text-emeraude")}>{engine?.ai_enabled ? "Voir l'Auto Trader" : "Activer l'IA"}</Link>}>
                  {engine?.ai_enabled ? "Aucune position. L'IA achètera lorsqu'un signal passera tous les contrôles de risque." : "Aucune position. Passez un ordre ou laissez l'IA gérer le portefeuille."}</Empty>}
              </Section>
              <Section title="Opportunités" aside={<Link to="/marches?tri=score" className="flex min-h-11 items-center text-[14px] text-emeraude">Classement</Link>}>
                <Query q={opp}>{(d) => d.items.length ? <>{d.items.map((a) => <AssetRow key={a.symbol} a={a} showScore />)}</> : <Empty>Les premiers scores apparaissent après le premier cycle d'analyse.</Empty>}</Query>
              </Section>
            </div>
          </div>
        </>)}</Query>
    </div>
  );
}
