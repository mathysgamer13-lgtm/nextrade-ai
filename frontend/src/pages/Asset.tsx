import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Star } from "lucide-react";
import { Link, useParams } from "react-router";
import { api, del, post, put, sym } from "../lib/api";
import { MARKETS, REGIMES, ago, big, date, dateTime, num, pct, price, share } from "../lib/format";
import { useQuote } from "../lib/live";
import type { Analysis, AssetDetail } from "../lib/types";
import ChartPanel from "./ChartPanel";
import { TradeRow } from "./History";
import { Bar, Flash, Roll } from "../ui/motion";
import { Button, Empty, Notice, Query, QuoteStatus, Section, Stat, Stats, Titre, VerdictText, cx, tone, useToast } from "../ui/kit";

export const useAsset = (symbol: string | undefined) => useQuery({ queryKey: ["asset", symbol], enabled: !!symbol, queryFn: () => api<AssetDetail>("/assets/" + sym(symbol!)), refetchInterval: 60_000 });

export default function AssetPage() {
  const { symbol = "" } = useParams();
  const q = useAsset(symbol);
  return <div className="mx-auto max-w-6xl px-5 pb-10 pt-5 lg:px-8"><Query q={q} rows={7}>{(a) => <Detail a={a} />}</Query></div>;
}
function Detail({ a }: { a: AssetDetail }) {
  const qc = useQueryClient(), toast = useToast();
  const quote = useQuote(a.symbol, a.quote, a.provider);
  const refresh = () => Promise.all([qc.invalidateQueries({ queryKey: ["asset", a.symbol] }), qc.invalidateQueries({ queryKey: ["assets"] }), qc.invalidateQueries({ queryKey: ["opportunities"] })]);
  const fav = useMutation({ mutationFn: () => a.favorite ? del(`/favorites/${sym(a.symbol)}`) : put(`/favorites/${sym(a.symbol)}`), onSuccess: refresh, onError: (e) => toast(e.message, true) });
  const run = useMutation({ mutationFn: () => post(`/assets/${sym(a.symbol)}/analyse`), onSuccess: () => { refresh(); toast("Analyse terminée"); }, onError: (e) => toast(e.message, true) });
  return (
    <>
      <header className="mb-4 flex items-start justify-between gap-3">
        <div className="min-w-0"><Titre>{a.name}</Titre><p className="text-brume">{a.symbol}, {MARKETS[a.market]}{a.exchange && a.exchange !== "Indice" ? `, ${a.exchange}` : ""}</p></div>
        <button type="button" aria-pressed={a.favorite} aria-label={a.favorite ? "Retirer des favoris" : "Ajouter aux favoris"} disabled={fav.isPending} onClick={() => fav.mutate()} className={cx("-mr-2 grid size-11 shrink-0 place-items-center", a.favorite ? "text-ambre" : "text-brume")}><Star size={22} fill={a.favorite ? "currentColor" : "none"} /></button>
      </header>
      <p className="titre text-[50px] font-medium leading-none">{quote ? <Flash value={quote.price}><Roll text={price(quote.price, quote.currency)} /></Flash> : "Aucun prix"}{quote?.change != null && <span className={cx("chiffre mt-2 block text-[18px] font-semibold tracking-normal", tone(quote.change))}>{pct(quote.change)}</span>}</p>
      <p className="mb-4 mt-2 text-[14px]"><QuoteStatus q={quote} long /></p>
      {a.provider_error && <Notice kind="warn">Le fournisseur ne répond pas : {a.provider_error}. Le dernier prix connu reste affiché avec son heure.</Notice>}
      {a.tradable ? <div className="mb-5 flex gap-3"><Link to={`/ordre?symbole=${sym(a.symbol)}`} className="inline-flex min-h-12 flex-1 items-center justify-center nacre reflet rounded-full px-4 font-semibold text-nuit transition-transform active:scale-[.96] sm:flex-none sm:px-10">Acheter</Link>
        {a.position && <Link to={`/ordre?symbole=${sym(a.symbol)}&sens=sell`} className="inline-flex min-h-12 flex-1 items-center justify-center verre rounded-full px-4 font-medium transition-transform active:scale-[.96] sm:flex-none sm:px-10">Vendre</Link>}</div>
        : <p className="mb-5 max-w-prose text-[14px] text-brume">Un indice ne s'achète pas directement. Cherchez un ETF qui le suit pour investir dessus.</p>}
      <ChartPanel a={a} />
      <div className="mt-8 lg:grid lg:grid-cols-2 lg:gap-10">
        <Section title="Analyse de l'IA" aside={<Button kind="text" busy={run.isPending} onClick={() => run.mutate()}>Analyser maintenant</Button>}>
          <p className="pt-3 text-[13px] text-brume">Analyse automatique, la même pour tous, utilisée pour le portefeuille virtuel. Ce n'est pas un conseil en investissement.</p>
          {a.full_analysis ? <AnalysisView x={a.full_analysis} ccy={a.currency} /> : <Empty>Cet actif n'a pas encore été analysé. Le moteur y viendra, ou lancez l'analyse vous-même.</Empty>}
        </Section>
        <div>
          <Section title="Fiche"><Stats><Stat label="Devise">{a.currency}</Stat><Stat label="Volume quotidien">{big(a.turnover_eur)}</Stat><Stat label="1 unité en euros">{quote && a.fx ? price(quote.price * a.fx, "EUR") : "n. d."}</Stat></Stats><p className="text-[13px] text-brume">Découvert par : {a.source}</p></Section>
          <Section title="Ce que disent les actualités">{a.news?.length ? <>
            <p className="pb-2 pt-3 text-[14px] text-brume">L'IA lit les titres de plusieurs sites chaque heure pour ce qu'elle détient ou pourrait acheter. Humeur sur 48 h : <span className={tone(a.news_mood?.score)}>{(a.news_mood?.score ?? 0) >= 0.2 ? "plutôt bonne" : (a.news_mood?.score ?? 0) <= -0.2 ? "plutôt mauvaise" : "partagée"}</span>.</p>
            {a.news.map((n) => <a key={n.url} href={n.url} target="_blank" rel="noopener noreferrer" className="filet flex gap-3 border-b py-3"><span aria-hidden className={cx("mt-2 size-2 shrink-0 rounded-full", n.sentiment >= 0.2 ? "bg-emeraude" : n.sentiment <= -0.2 ? "bg-corail" : "bg-ligne")} /><span className="min-w-0"><span className="block">{n.title}</span><span className="text-[13px] text-brume">{n.source}, {ago(n.at)}</span></span></a>)}
          </> : <Empty>Pas encore d'actualité lue pour cet actif. L'IA se renseigne d'abord sur ses positions et ses meilleures pistes.</Empty>}</Section>
          <Section title="Vos transactions">{a.trades.length ? a.trades.map((t) => <TradeRow key={t.id} t={t} />) : <Empty>Aucune transaction sur cet actif.</Empty>}</Section>
        </div>
      </div>
    </>
  );
}
function Score({ v }: { v: number }) {
  const C = 2 * Math.PI * 40;
  return <span className="relative grid size-24 shrink-0 place-items-center"><svg viewBox="0 0 92 92" className="absolute inset-0 -rotate-90" aria-hidden><defs><linearGradient id="sc"><stop stopColor="#b9ecd9" /><stop offset=".5" stopColor="#f3e6cf" /><stop offset="1" stopColor="#f2c6cf" /></linearGradient></defs><circle cx="46" cy="46" r="40" fill="none" stroke="#211e1d" strokeWidth="5" /><g strokeDasharray={`${(C * v) / 100} ${C}`}><circle cx="46" cy="46" r="40" fill="none" stroke="url(#sc)" strokeWidth="5" strokeLinecap="round" /></g></svg><span className="titre text-[38px] font-medium leading-none"><Roll text={String(Math.round(v))} /></span></span>;
}
function AnalysisView({ x, ccy }: { x: Analysis; ccy: string }) {
  const i = x.indicators;
  return (
    <>
      <div className="flex items-center gap-4 py-4"><Score v={x.score} /><span><b className="text-[18px] font-semibold"><VerdictText v={x.verdict} /></b><span className="block text-[13px] text-brume">{REGIMES[x.regime]}, analysé {ago(x.created_at)}</span></span></div>
      <ul className="mb-5">{x.components.map((c) => (
        <li key={c.label} className="py-2"><div className="flex justify-between gap-3 text-[14px]"><span>{c.label}</span><span className="chiffre text-brume">{!c.max && c.points > 0 && "+"}{num(c.points, c.max ? 0 : 1)}{c.max ? ` / ${c.max}` : ""}</span></div>
          {c.max > 0 && <div className="my-1"><Bar value={c.points / c.max} /></div>}
          <p className="text-[13px] text-brume">{c.detail}</p></li>))}</ul>
      <Stats className="filet border-t">
        <Stat label="RSI">{num(i.rsi, 0)}</Stat><Stat label="MACD" tone={tone(i.macd_hist)}>{(i.macd_hist ?? 0) > 0 ? "Au-dessus" : "En dessous"}</Stat><Stat label="Volatilité (ATR)">{share(i.atr_pct)}</Stat>
        <Stat label="Élan sur 20 bougies" tone={tone(i.roc20)}>{pct(i.roc20)}</Stat><Stat label="Support">{price(i.support, ccy)}</Stat><Stat label="Résistance">{price(i.resistance, ccy)}</Stat>
        <Stat label="Force de tendance">{num(i.adx, 0)}</Stat><Stat label="Volume relatif">{i.volume_ratio == null ? "n. d." : `× ${num(i.volume_ratio, 1)}`}</Stat><Stat label="Rang de volatilité">{share(i.vol_rank)}</Stat>
      </Stats>
      <p className="mt-2 text-[13px] text-brume">Calculé sur des bougies de {x.interval === "4h" ? "4 heures" : "1 jour"}, la dernière ouverte le {x.interval === "4h" ? dateTime(x.bar_ts) : date(x.bar_ts)}.</p>
    </>
  );
}
