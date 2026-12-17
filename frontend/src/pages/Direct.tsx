import { useInfiniteQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { ArrowDownLeft, ArrowUpRight, Ban, BrainCircuit, CircleAlert, GraduationCap, Minus, ScanSearch, SlidersHorizontal } from "lucide-react";
import { useEffect, useMemo, useState, type ComponentType } from "react";
import { Link } from "react-router";
import { useEngine } from "../app";
import { api, sym } from "../lib/api";
import { MARKETS, ORIGINS, REGIMES, VERDICTS, dateTime, duration, eur, pct } from "../lib/format";
import { useActs, useLiveState } from "../lib/live";
import type { Act, ActivityKind, Engine } from "../lib/types";
import { Button, Checks, Empty, Failure, Page, Segmented, Sheet, Skeleton, Stat, Stats, cx, tone } from "../ui/kit";
import { Bar, Roll, useGlide } from "../ui/motion";
import { RGB, Sismo } from "../ui/scenes";

type Filter = "all" | "decisions" | "lessons" | "analyses";
type Feed = { items: Act[]; more: boolean };
const LOOK: Record<ActivityKind, [ComponentType<{ size?: number }>, string]> = {
  analysis: [ScanSearch, "verre text-lilas"], buy: [ArrowDownLeft, "nacre text-nuit"], sell: [ArrowUpRight, "bg-papier text-nuit"], rejected: [Ban, "bg-relief text-corail"], skipped: [Minus, "bg-relief text-brume"],
  lesson: [GraduationCap, "bg-ambre text-nuit"], learning: [BrainCircuit, "bg-relief text-ambre"], params: [SlidersHorizontal, "bg-relief text-brume"], incident: [CircleAlert, "bg-relief text-ambre"], error: [CircleAlert, "bg-relief text-corail"],
  cycle: [ScanSearch, "bg-relief text-brume"], cycle_end: [ScanSearch, "bg-relief text-brume"],
};
const GROUP: Record<Filter, ActivityKind[] | null> = { all: null, decisions: ["buy", "sell", "rejected", "skipped"], lessons: ["lesson", "learning"], analyses: ["analysis"] };
const VIDE: Record<Filter, string> = {
  all: "Rien pour l'instant : la première analyse démarre avec le moteur.", decisions: "Aucune décision pour l'instant. Achats, ventes et refus apparaîtront ici avec leur raison.",
  lessons: "Aucune leçon pour l'instant. L'IA fait le bilan de chaque position après l'avoir vendue.", analyses: "Aucune analyse en mémoire.",
};

export default function Direct() {
  const qc = useQueryClient(), e = useEngine().data, acts = useActs(), ws = useLiveState();
  const [filter, setFilter] = useState<Filter>("all"), [open, setOpen] = useState<Act | null>(null);
  const q = useInfiniteQuery({
    queryKey: ["activity", filter], initialPageParam: "", refetchInterval: ws === "open" ? 120_000 : 30_000,
    queryFn: ({ pageParam }) => api<Feed>(`/activity?kind=${filter}&limit=50${pageParam ? `&before=${encodeURIComponent(pageParam)}` : ""}`), getNextPageParam: (l) => l.more ? l.items.at(-1)!.at : undefined,
  });
  // À la fin d'un passage, la base contient tout ce qui vient d'être vu en direct : on ne garde que sa version.
  const ended = acts.findLast((a) => a.kind === "cycle_end")?.k;
  useEffect(() => { if (ended) qc.setQueryData<InfiniteData<Feed>>(["activity", filter], (d) => d && { pages: d.pages.slice(0, 1), pageParams: d.pageParams.slice(0, 1) }), qc.invalidateQueries({ queryKey: ["activity"] }); }, [ended]);
  const stored = q.data?.pages.flatMap((p) => p.items) ?? [];
  const newest = stored[0]?.at ?? "";
  const rows = useMemo(() => {
    const known = new Set(stored.slice(0, 80).map((a) => a.kind + a.symbol + a.title)), want = GROUP[filter];
    const fresh = acts.filter((a) => a.kind !== "cycle" && a.kind !== "cycle_end" && (!want || want.includes(a.kind)) && a.at > newest && !known.has(a.kind + a.symbol + a.title)).reverse();
    return [...fresh.map((a) => ({ ...a, id: "v" + a.k })), ...stored];
  }, [acts, q.data, filter]);
  const marks = useMemo(() => {
    const color = (v?: string) => v === "buy" ? RGB.gain : v === "watch" ? RGB.or : RGB.gris, mk = (a: Act) => ({ k: a.symbol + a.at.slice(0, 15), v: a.data.score ?? 0, c: color(a.data.verdict) });
    const old = stored.filter((a) => a.kind === "analysis").slice(0, 40).reverse().map(mk), seen = new Set(old.map((m) => m.k));
    return [...old, ...acts.filter((a) => a.kind === "analysis").map(mk).filter((m) => !seen.has(m.k))];
  }, [acts, q.data]);
  const list = useGlide<HTMLOListElement>(rows[0]?.id);
  return (
    <Page title="En direct" scene={<Sismo marks={marks} busy={e?.state === "running"} />} aside={<Link to="/auto" className="flex min-h-11 items-center font-medium text-perle">Régler l'IA</Link>}>
      <Now e={e} acts={acts} />
      <Segmented label="Filtrer" value={filter} onChange={setFilter} options={[["all", "Tout"], ["decisions", "Décisions"], ["lessons", "Leçons"], ["analyses", "Analyses"]]} />
      <div className="mt-2 max-w-3xl">
        {q.error && !rows.length ? <Failure error={q.error} retry={() => q.refetch()} /> : q.isPending ? <Skeleton rows={7} /> : !rows.length ? <Empty>{VIDE[filter]}</Empty>
          : <ol ref={list}>{rows.map((a) => <Row key={a.id} a={a} onOpen={() => setOpen(a)} />)}</ol>}
        {q.hasNextPage && <Button className="mt-4" busy={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>Afficher plus</Button>}
      </div>
      {open && <Detail a={open} onClose={() => setOpen(null)} />}
    </Page>
  );
}

/** Passage en cours : ce que le moteur regarde à l'instant, et ce qu'il a déjà fait. */
function Now({ e, acts }: { e?: Engine; acts: Act[] }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(t); }, []);
  const start = acts.findLastIndex((a) => a.kind === "cycle"), since = acts.slice(Math.max(0, start)), on = e?.state === "running" || (start >= 0 && !since.some((a) => a.kind === "cycle_end") && Date.now() - +new Date(since[0].at) < 240_000);
  const seen = since.filter((a) => a.kind === "analysis"), now = seen.at(-1), done = since.filter((a) => a.kind === "buy" || a.kind === "sell").length, left = e?.last_cycle_at ? e.interval_seconds - (Date.now() - +new Date(e.last_cycle_at)) / 1000 : null;
  return (
    <section aria-label="Passage en cours" className="mb-6 overflow-hidden verre rounded-[28px] p-6">
      <p className="text-[14px] text-brume">{on ? "L'IA analyse en ce moment" : "Prochaine analyse"}</p>
      <div className="mt-1 flex min-h-13 items-center justify-between gap-4">
        {on ? now ? <Link to={`/actif/${sym(now.symbol)}`} key={now.k} className="souffle min-w-0"><span className="block titre truncate text-[32px] font-medium leading-tight">{now.title}</span><span className="block truncate text-[14px] text-brume">{now.detail}</span></Link> : <p className="titre text-[32px] font-medium leading-tight">Positions et seuils</p>
          : <p className="titre text-[32px] font-medium leading-tight">{left == null ? "En attente" : left > 1 ? `dans ${left > 90 ? `${Math.ceil(left / 60)} min` : duration(left)}` : "d'un instant à l'autre"}</p>}
        {on && now && <span className={cx("titre shrink-0 text-[52px] font-medium leading-none", { buy: "text-emeraude", watch: "text-ambre", avoid: "text-brume" }[now.data.verdict ?? "avoid"])}><Roll text={String(Math.round(now.data.score ?? 0))} /></span>}
      </div>
      <div className="mt-4">{on ? <div className="balayage h-1.5 rounded-full bg-relief" /> : <Bar value={left == null || !e ? 0 : 1 - left / e.interval_seconds} track="bg-relief" />}</div>
      <p className="chiffre mt-3 text-[14px] text-brume">{seen.length ? `${seen.length} actif${seen.length > 1 ? "s" : ""} analysé${seen.length > 1 ? "s" : ""} ${on ? "depuis le début du passage" : "au dernier passage"}${done ? `, ${done} ordre${done > 1 ? "s" : ""} exécuté${done > 1 ? "s" : ""}` : ", aucun ordre"}` : e && !e.ai_enabled ? "L'IA observe sans acheter : elle est suspendue." : "Les analyses défilent ici pendant chaque passage."}</p>
    </section>
  );
}
function Row({ a, onOpen }: { a: Act; onOpen: () => void }) {
  const [Icon, c] = LOOK[a.kind] ?? LOOK.params, d = a.data;
  return (
    <li data-k={a.id}><button type="button" onClick={onOpen} className={cx("filet flex w-full items-start gap-3 border-b text-left transition-colors active:bg-encre", a.kind === "analysis" || a.kind === "skipped" ? "py-2.5" : "py-3.5")}>
      <span className={cx("mt-0.5 grid size-8 shrink-0 place-items-center rounded-full", c)}><Icon size={16} /></span>
      <span className="min-w-0 flex-1"><span className={cx("block", a.kind === "analysis" ? "truncate" : "font-medium")}>{a.title}</span><span className="line-clamp-3 text-[14px] text-brume">{a.detail}</span><time dateTime={a.at} className="text-[13px] text-brume">{dateTime(a.at)}</time></span>
      <span className="chiffre shrink-0 text-right">{a.kind === "analysis" ? <span className={cx("titre text-[25px] font-medium", { buy: "text-emeraude", watch: "text-ambre", avoid: "text-brume" }[d.verdict ?? "avoid"])}>{Math.round(d.score ?? 0)}</span>
        : d.pnl != null ? <><span className={cx("block font-medium", tone(d.pnl))}>{eur(d.pnl, true)}</span><span className={cx("text-[13px]", tone(d.pct))}>{pct(d.pct)}</span></> : a.kind === "buy" && d.amount != null ? eur(d.amount) : null}</span>
    </button></li>
  );
}
function Detail({ a, onClose }: { a: Act; onClose: () => void }) {
  const d = a.data;
  return (
    <Sheet title={a.title} onClose={onClose}>
      {a.detail && <p className="mb-3">{a.detail}</p>}
      <Stats className="pt-0">{d.amount != null && <Stat label="Montant">{eur(d.amount)}</Stat>}{d.pnl != null && <Stat label="Résultat" tone={tone(d.pnl)}>{eur(d.pnl, true)}</Stat>}{d.pct != null && <Stat label="Rendement" tone={tone(d.pct)}>{pct(d.pct)}</Stat>}{d.score != null && <Stat label="Score">{Math.round(d.score)}</Stat>}
        {d.verdict && <Stat label="Avis">{VERDICTS[d.verdict]}</Stat>}{d.regime && <Stat label="Marché">{REGIMES[d.regime]}</Stat>}{d.market && <Stat label="Type">{MARKETS[d.market]}</Stat>}{d.strategy && <Stat label="Stratégie">{d.strategy}</Stat>}{d.origin && <Stat label="Origine">{ORIGINS[d.origin]}</Stat>}</Stats>
      {!!d.checks?.length && <Checks items={d.checks} all />}{!!d.passed && <p className="mt-2 text-[14px] text-brume">{d.passed} contrôle{d.passed > 1 && "s"} de risque validé{d.passed > 1 && "s"}.</p>}
      <p className="mt-3 text-[13px] text-brume">{dateTime(a.at)}</p>
      {a.symbol && <Link to={`/actif/${sym(a.symbol)}`} className="mt-2 inline-flex min-h-11 items-center text-perle">Voir la fiche de l'actif</Link>}
      {a.kind === "lesson" && <Link to="/lecons" className="ml-6 mt-2 inline-flex min-h-11 items-center text-perle">Toutes les leçons</Link>}
    </Sheet>
  );
}
