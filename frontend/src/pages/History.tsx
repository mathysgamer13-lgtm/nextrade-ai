import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { api, sym } from "../lib/api";
import { ORIGINS, PROVIDERS, REGIMES, STRATS, dateTime, eur, num, pct, price } from "../lib/format";
import type { Regime, Trade } from "../lib/types";
import { Collier, RGB } from "../ui/scenes";
import { Button, Empty, Page, Query, Segmented, Sheet, Stat, Stats, cx, tone } from "../ui/kit";

export function TradeRow({ t }: { t: Trade }) {
  const [open, set] = useState(false);
  return <>
    <button type="button" onClick={() => set(true)} className="filet flex min-h-15 w-full items-center gap-3 border-b py-2.5 text-left active:bg-encre">
      <span className="min-w-0 flex-1"><span className="block truncate">{t.side === "buy" ? "Achat" : "Vente"} {t.name}</span><span className="block truncate text-[13px] text-brume">{dateTime(t.executed_at)}, {ORIGINS[t.origin]}</span></span>
      <span className="chiffre shrink-0 text-right"><span className="block">{eur(t.notional_eur)}</span>{t.realized_pnl_eur != null && <span className={cx("block text-[14px]", tone(t.realized_pnl_eur))}>{eur(t.realized_pnl_eur, true)} ({pct(t.realized_pct)})</span>}</span></button>
    {open && <Sheet title={`${t.side === "buy" ? "Achat" : "Vente"} ${t.name}`} onClose={() => set(false)}>
      <Stats className="pt-0"><Stat label="Quantité">{num(t.qty, 8)}</Stat><Stat label="Prix exécuté">{price(t.fill_price, t.currency)}</Stat><Stat label="Prix reçu">{price(t.ref_price, t.currency)}</Stat><Stat label="Taux de change">{num(t.fx, 5)}</Stat><Stat label="Frais">{eur(t.fee_eur)}</Stat><Stat label="Slippage">{eur(t.slippage_eur)}</Stat>{t.strategy && <Stat label="Stratégie">{STRATS[t.strategy] ?? t.strategy}</Stat>}{t.regime && <Stat label="Marché">{REGIMES[t.regime as Regime]}</Stat>}{t.score != null && <Stat label="Score">{num(t.score, 0)}</Stat>}</Stats>
      {t.reason && <p className="my-3">{t.reason}</p>}<p className="text-[13px] text-brume">Exécuté le {dateTime(t.executed_at)}. Prix de {PROVIDERS[t.quote_provider] ?? t.quote_provider} daté du {dateTime(t.quote_as_of)}.</p>
      <Link to={`/actif/${sym(t.symbol)}`} className="mt-4 inline-flex min-h-11 items-center text-perle">Voir la fiche de l'actif</Link></Sheet>}
  </>;
}
export default function HistoryPage() {
  const [origin, setOrigin] = useState("all"), [n, setN] = useState(50);
  const q = useQuery({ queryKey: ["trades", origin, n], placeholderData: keepPreviousData, queryFn: () => api<{ items: Trade[]; total: number }>(`/trades?limit=${n}` + (origin === "all" ? "" : `&origin=${origin}`)) });
  return (
    <Page title="Historique" scene={<Collier label={`${q.data?.items.length ?? 0} dernières transactions`} beads={(q.data?.items ?? []).map((t) => ({ c: t.side === "buy" ? RGB.clair : (t.realized_pnl_eur ?? 0) >= 0 ? RGB.gain : RGB.perte, full: t.side === "sell" }))} />} aside={<a href="/api/trades.csv" download className="flex min-h-11 items-center gap-2 text-perle"><Download size={18} />Exporter en CSV</a>}>
      <Segmented label="Origine" value={origin} onChange={setOrigin} options={[["all", "Toutes"], ["auto", "IA"], ["manual", "Manuelles"], ["stop_loss", "Stop Loss"], ["take_profit", "Take Profit"]]} />
      <Query q={q} rows={8}>{(d) => d.items.length ? <><div key={origin} className="cascade">{d.items.map((t) => <div key={t.id}><TradeRow t={t} /></div>)}</div><p className="py-4 text-[13px] text-brume">{d.items.length} transactions sur {d.total}</p>{d.items.length < d.total && n < 500 && <Button busy={q.isFetching} onClick={() => setN(n + 100)}>Afficher plus</Button>}</> : <Empty>{origin === "all" ? "Aucune transaction pour l'instant." : "Aucune transaction de ce type."}</Empty>}</Query>
    </Page>
  );
}
