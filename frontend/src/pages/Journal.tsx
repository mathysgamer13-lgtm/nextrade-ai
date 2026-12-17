import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, sym } from "../lib/api";
import { REGIMES, STRATS, dateTime } from "../lib/format";
import type { Regime, Verdict } from "../lib/types";
import { DecisionRow, type Decision } from "./Auto";
import { Collier, RGB } from "../ui/scenes";
import { Button, Empty, Failure, Page, Segmented, Skeleton, VerdictText } from "../ui/kit";

interface Mem { id: number; at: string; kind: string; title: string; detail: string; symbol: string }
interface Ana { id: number; at: string; symbol: string; name: string; score: number; verdict: Verdict; regime: Regime; strategy: string }
const KINDS: [string, string][] = [["memory", "Tout"], ["learning", "Apprentissage"], ["decisions", "Décisions"], ["analyses", "Analyses"], ["error", "Erreurs"], ["params", "Réglages"], ["incident", "Incidents"]];
const COLOR: Record<string, string> = { learning: "bg-ambre", error: "bg-corail", incident: "bg-lilas", params: "bg-brume", trade: "bg-papier" };
const VIDE: Record<string, string> = { learning: "Aucune séance d'apprentissage pour l'instant.", error: "Aucune erreur relevée.", incident: "Aucune interruption ni panne de données.", params: "Aucun changement de réglage.", decisions: "Aucune décision d'achat ou de vente.", analyses: "Aucune analyse en mémoire.", memory: "La mémoire se remplira dès le premier cycle." };

export default function Journal() {
  const [tab, setTab] = useState("memory");
  const q = useInfiniteQuery({
    queryKey: ["journal", tab], initialPageParam: 0,
    queryFn: ({ pageParam }) => { const b = `limit=40${pageParam ? `&before=${pageParam}` : ""}`; return api<(Mem | Ana | Decision)[]>(tab === "decisions" ? `/brain/decisions?${b}` : tab === "analyses" ? `/brain/analyses?${b}` : `/brain/memory?${b}${tab === "memory" ? "" : `&kind=${tab}`}`); },
    getNextPageParam: (l) => l.length === 40 ? l[39].id : undefined,
  });
  const rows = q.data?.pages.flat() ?? [];
  return (
    <Page title="Journal d'apprentissage" scene={<Collier label="Derniers événements" beads={rows.slice(0, 60).map((r) => ({ c: "score" in r && !("side" in r) ? RGB.lilas : "side" in r ? (r.outcome === "executed" ? RGB.gain : r.outcome === "rejected" ? RGB.perte : RGB.gris) : ({ learning: RGB.or, error: RGB.perte, incident: RGB.rose, params: RGB.gris, trade: RGB.clair } as Record<string, string>)[r.kind] ?? RGB.gris, full: true, r: 5.5 }))} />}>
      <Segmented label="Type d'entrée" value={tab} onChange={setTab} options={KINDS} />
      <div className="mt-2 max-w-3xl">
        {q.error ? <Failure error={q.error} retry={() => q.refetch()} /> : q.isPending ? <Skeleton rows={7} /> : !rows.length ? <Empty>{VIDE[tab]}</Empty> : tab === "decisions" ? (rows as Decision[]).map((d) => <DecisionRow key={d.id} d={d} />)
          : tab === "analyses" ? (rows as Ana[]).map((a) => <Link key={a.id} to={`/actif/${sym(a.symbol)}`} className="filet flex min-h-14 items-center gap-3 border-b py-2"><span className="chiffre w-9 text-[20px] font-semibold">{Math.round(a.score)}</span><span className="min-w-0"><span className="block truncate">{a.name}</span><span className="text-[13px] text-brume">{dateTime(a.at)}, <VerdictText v={a.verdict} />, {REGIMES[a.regime]}{a.strategy && `, ${STRATS[a.strategy]}`}</span></span></Link>)
            : (rows as Mem[]).map((m) => <article key={m.id} className="filet flex gap-3 border-b py-3"><span aria-hidden className={`mt-2 size-2 shrink-0 rounded-full ${COLOR[m.kind]}`} /><div className="min-w-0"><h2 className="text-[15px] font-medium">{m.title}</h2><p className="whitespace-pre-line break-words text-[14px] text-brume">{m.detail}</p><time className="text-[13px] text-brume" dateTime={m.at}>{dateTime(m.at)}</time></div></article>)}
        {q.hasNextPage && <Button className="mt-4" busy={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>Afficher plus</Button>}
      </div>
    </Page>
  );
}
