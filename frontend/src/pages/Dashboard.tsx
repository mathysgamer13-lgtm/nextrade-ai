import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { eur, pct } from "../lib/format";
import { useLivePortfolio } from "../lib/live";
import type { Asset, Engine, Point, Portfolio } from "../lib/types";
import { isInstalled, isIOS } from "../lib/push";
import { useEngine, useOwner } from "../app";
import { Orbite } from "../ui/Orbite";
import { EquityArea } from "../ui/charts";
import { Bar, Roll } from "../ui/motion";
import { openChat, useChat } from "../ui/Parler";
import { Profils } from "../ui/Profils";
import { PositionRow } from "./Portfolio";
import { AssetRow, Empty, Notice, Query, Section, Segmented, Skeleton, Stat, tone } from "../ui/kit";

export default function Dashboard() {
  const pf = useQuery({ queryKey: ["portfolio"], queryFn: () => api<Portfolio>("/portfolio"), refetchInterval: 30_000 });
  const engine = useEngine().data, owner = useOwner();
  const [tip, setTip] = useState(() => { try { return isIOS && !isInstalled && !localStorage.getItem("nt-tip"); } catch { return false; } });
  const hide = () => { try { localStorage.setItem("nt-tip", "1"); } catch { /* sans conséquence */ } setTip(false); };
  return (
    <div className="relative mx-auto max-w-6xl pb-10">
      <h1 className="sr-only">Accueil</h1>
      <div className="px-5 pt-5 lg:px-8">
        {tip && <Notice action={<button type="button" className="text-perle" onClick={hide}>Compris</button>}>Pour installer l'application : touchez Partager dans Safari, puis « Sur l'écran d'accueil ».</Notice>}
        {engine?.halted && <Notice kind="bad" action={<Link to="/risques" className="text-perle">Examiner</Link>}>Coupe-circuit déclenché : {engine.halt_reason}. Aucun nouvel achat avant votre accord.</Notice>}
      </div>
      {owner && <div className="mb-3 px-5 lg:px-8"><Profils at="virtuel" /></div>}
      <Query q={pf} rows={6}>{(p) => <Home base={p} engine={engine} />}</Query>
    </div>
  );
}
function Home({ base, engine }: { base: Portfolio; engine?: Engine }) {
  const p = useLivePortfolio(base);
  const [days, setDays] = useState("30");
  const eq = useQuery({ queryKey: ["equity", days], queryFn: () => api<Point[]>(`/portfolio/equity?days=${days}`), refetchInterval: 120_000 });
  const opp = useQuery({ queryKey: ["opportunities"], queryFn: () => api<{ items: Asset[] }>("/opportunities?limit=8"), refetchInterval: 60_000 });
  const goal = useChat().data?.mandate.goal;
  return (
    <>
      <div className="lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:items-center lg:gap-6 lg:px-8">
        <div className="px-5 lg:px-0">
          <p className="text-brume">Capital virtuel</p>
          <p className="titre text-[62px] font-medium leading-none lg:text-[92px]"><Roll text={eur(p.equity)} /></p>
          <p className="chiffre mt-2 text-[17px]"><span className={tone(p.day_change)}>{eur(p.day_change, true)} aujourd'hui</span><span className="text-brume"> et </span><span className={tone(p.total_return)}>{pct(p.total_return)} depuis le départ</span></p>
          {goal && <button type="button" onClick={openChat} className="mt-4 block w-full max-w-sm text-left"><span className="mb-1.5 flex justify-between text-[14px]"><span className="text-brume">Objectif : {eur(goal.eur)} de gain</span><span className="chiffre">{eur(goal.done, true)}</span></span><Bar value={Math.max(0, Math.min(1, goal.done / goal.eur))} /></button>}
        </div>
        <div className="mt-2 lg:mt-0"><Orbite positions={p.positions} cash={p.cash} equity={p.equity} ai={!!engine?.ai_enabled && !engine.halted} running={engine?.state === "running"} mood={Math.max(-1, Math.min(1, p.day_return * 25))} /></div>
      </div>
      {!p.positions.length && <div className="px-5 lg:px-8"><Empty action={<Link to="/auto" className="text-perle">{engine?.ai_enabled ? "Régler l'IA" : "Activer l'IA"}</Link>}>{engine?.ai_enabled ? "Aucune position pour l'instant. L'IA achètera lorsqu'un signal passera tous les contrôles de risque." : "Aucune position pour l'instant. Passez un ordre, ou laissez l'IA gérer le portefeuille."}</Empty></div>}
      <div className="mt-4">
        {eq.data && eq.data.length > 1 ? <EquityArea key={days} points={eq.data} reference={p.initial} /> : eq.isPending ? <Skeleton rows={1} h="h-52" /> : <div className="px-5 lg:px-8"><Empty>La courbe du capital se trace à partir du deuxième relevé du moteur, environ un quart d'heure après sa mise en route.</Empty></div>}
      </div>
      <div className="px-5 lg:px-8">
        <Segmented label="Période" value={days} onChange={setDays} options={[["1", "1 jour"], ["7", "7 jours"], ["30", "1 mois"], ["365", "1 an"], ["3650", "Tout"]]} />
        <dl className="filet mb-8 mt-2 grid grid-cols-3 gap-4 border-y py-3.5"><Stat label="Disponible"><Roll text={eur(p.cash)} /></Stat><Stat label="Investi"><Roll text={eur(p.exposure)} /></Stat><Stat label="Plus-value latente" tone={tone(p.unrealized)}><Roll text={eur(p.unrealized, true)} /></Stat></dl>
        <div className="lg:grid lg:grid-cols-2 lg:gap-10">
          {!!p.positions.length && <Section title="Positions" aside={<Link to="/portefeuille" className="flex min-h-11 items-center text-[14px] text-perle">Tout voir</Link>}>{[...p.positions].sort((a, b) => b.cost - a.cost).slice(0, 6).map((x) => <PositionRow key={x.symbol} p={x} />)}</Section>}
          <Section title="Opportunités" aside={<Link to="/marches?tri=score" className="flex min-h-11 items-center text-[14px] text-perle">Classement</Link>}>
            <Query q={opp}>{(d) => d.items.length ? <>{d.items.map((a) => <AssetRow key={a.symbol} a={a} showScore />)}</> : <Empty>Les premiers scores apparaissent après le premier cycle d'analyse.</Empty>}</Query>
          </Section>
        </div>
      </div>
    </>
  );
}
