import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, sym } from "../lib/api";
import { pct, price } from "../lib/format";
import { useQuote } from "../lib/live";
import type { Asset, AssetDetail } from "../lib/types";
import { useAsset } from "./Asset";
import ChartPanel from "./ChartPanel";
import { useSearch } from "./Search";
import { Field, Page, Query, QuoteStatus, Segmented, cx, tone } from "../ui/kit";

/** Choix d'un actif parmi la recherche ; sert aussi au backtest et aux ordres. */
export function AssetPicker({ onPick, label = "Actif", tradable }: { onPick: (a: Asset) => void; label?: string; tradable?: boolean }) {
  const [text, setText] = useState("");
  const { term, query } = useSearch(text);
  return (
    <div><Field label={label} type="search" autoCapitalize="none" autoCorrect="off" maxLength={40} placeholder="Rechercher un nom ou un symbole" value={text} onChange={(e) => setText(e.target.value)} />
      {term && <div className="-mt-2 mb-4"><Query q={query} rows={3}>{(d) => { const items = d.items.filter((a) => !tradable || a.tradable).slice(0, 8); return items.length ? <>{items.map((a) => (
        <button type="button" key={a.symbol} onClick={() => { onPick(a); setText(""); }} className="filet flex min-h-12 w-full items-center justify-between gap-3 border-b py-2 text-left active:bg-encre"><span className="truncate">{a.name}</span><span className="chiffre shrink-0 text-brume">{a.symbol}</span></button>))}</> : <p className="text-brume">Aucun résultat pour « {term} ».</p>; }}</Query></div>}
    </div>
  );
}
export default function Charts() {
  const [params, setParams] = useSearchParams();
  const symbol = params.get("symbole") ?? "BTCUSDT";
  const pick = (s: string) => setParams({ symbole: s }, { replace: true });
  const favs = useQuery({ queryKey: ["assets", "favs"], queryFn: () => api<{ items: Asset[] }>("/assets?favorites=true&limit=20") });
  const q = useAsset(symbol);
  const quick: [string, string][] = (favs.data?.items ?? []).map((a) => [a.symbol, a.name]);
  if (!quick.some(([s]) => s === symbol)) quick.unshift([symbol, q.data?.name ?? symbol]);
  return (
    <Page title="Graphiques">
      <AssetPicker onPick={(a) => pick(a.symbol)} />
      <Segmented label="Favoris" value={symbol} onChange={pick} options={quick} />
      <div className="mt-3"><Query q={q} rows={6}>{(a) => <Head a={a} />}</Query></div>
    </Page>
  );
}
function Head({ a }: { a: AssetDetail }) {
  const quote = useQuote(a.symbol, a.quote, a.provider);
  return <><div className="mb-2 flex flex-wrap items-baseline gap-x-4"><Link to={`/actif/${sym(a.symbol)}`} className="text-[18px] font-semibold">{a.name}</Link><span className="chiffre text-[18px]">{quote ? price(quote.price, quote.currency) : "Aucun prix"}</span><span className={cx("chiffre", tone(quote?.change))}>{quote?.change != null && pct(quote.change)}</span><span className="text-[13px]"><QuoteStatus q={quote} long /></span></div><ChartPanel a={a} height={520} /></>;
}
