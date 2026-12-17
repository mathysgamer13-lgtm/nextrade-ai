import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { ApiError, api, post, sym } from "../lib/api";
import { PROVIDERS, dateTime, eur, num, price, share } from "../lib/format";
import { useQuote } from "../lib/live";
import type { AssetDetail, Check, Portfolio, Trade } from "../lib/types";
import { useAsset } from "./Asset";
import { AssetPicker } from "./Charts";
import { Eclat } from "../ui/scenes";
import { Button, Checks, Failure, Field, Notice, Page, Query, QuoteStatus, Section, Segmented, Stat, Stats } from "../ui/kit";

interface Preview { approved: boolean; reason: string; checks: Check[]; price: number; fill_price: number; currency: string; amount_eur: number; qty: number | null; fee_eur: number; atr: number | null; provider: string; as_of: string; realtime: boolean }
export default function OrderPage() {
  const [params, setParams] = useSearchParams();
  const symbol = params.get("symbole");
  const q = useAsset(symbol ?? undefined);
  return (
    <Page title="Acheter / Vendre" aside={symbol && <button type="button" className="min-h-11 text-perle" onClick={() => setParams({})}>Changer d'actif</button>}>
      {!symbol ? <AssetPicker label="Que voulez-vous acheter ou vendre ?" tradable onPick={(a) => setParams({ symbole: a.symbol })} /> : <Query q={q}>{(a) => <Form key={a.symbol} a={a} side0={params.get("sens") === "sell" && a.position ? "sell" : "buy"} />}</Query>}
    </Page>
  );
}
const n = (s: string) => { const x = Number(s.replace(",", ".").replace(/\s/g, "")); return s.trim() && Number.isFinite(x) ? x : null; };
function useDebounced<T>(v: T, ms = 500) { const [d, set] = useState(v); const k = JSON.stringify(v); useEffect(() => { const t = setTimeout(() => set(v), ms); return () => clearTimeout(t); }, [k]); return d; }

function Form({ a, side0 }: { a: AssetDetail; side0: "buy" | "sell" }) {
  const qc = useQueryClient();
  const pf = useQuery({ queryKey: ["portfolio"], queryFn: () => api<Portfolio>("/portfolio") });
  const quote = useQuote(a.symbol, a.quote, a.provider);
  const atr = a.full_analysis?.indicators.atr_pct;
  const [side, setSide] = useState(side0), [amount, setAmount] = useState("100"), [fraction, setFraction] = useState("1"), [full, setFull] = useState(false);
  const [stop, setStop] = useState(() => String(Math.max(1, Math.min(25, Number(((atr ?? 0.02) * 250).toFixed(1))))).replace(".", ",")), [take, setTake] = useState("");
  const [id, setId] = useState(() => crypto.randomUUID());
  const buy = side === "buy", amt = n(amount), sl = n(stop), tp = n(take), ref = quote?.price;
  const bad = buy && (!amt || amt <= 0) ? "Indiquez un montant" : buy && sl != null && (sl <= 0 || sl >= 100) ? "Le stop doit être compris entre 0 et 100 %" : buy && tp != null && tp <= 0 ? "L'objectif doit être positif" : null;
  const body = { symbol: a.symbol, side, amount_eur: buy ? amt : undefined, fraction: buy ? 1 : Number(fraction), stop_loss: buy && sl && ref ? ref * (1 - sl / 100) : null, take_profit: buy && tp && ref ? ref * (1 + tp / 100) : null };
  const asked = useDebounced({ side, amt, sl, tp, fraction });
  const pv = useQuery({ queryKey: ["preview", a.symbol, asked], enabled: !bad && !!ref, queryFn: () => post<Preview>("/orders/preview", { ...body, order_id: id }), refetchInterval: 30_000, retry: false, gcTime: 0 });
  const go = useMutation({ mutationFn: () => post<Trade>("/orders", { ...body, order_id: id }), onSuccess: () => { for (const k of ["portfolio", "asset", "trades", "equity", "risk"]) qc.invalidateQueries({ queryKey: [k] }); }, onSettled: () => setId(crypto.randomUUID()) });
  const cash = pf.data?.cash ?? 0;
  if (go.data) {
    const t = go.data;
    return <div className="mx-auto max-w-xl"><Eclat /><h2 className="titre mb-1 text-center text-[30px] font-medium">{t.side === "buy" ? "Achat virtuel exécuté" : "Vente virtuelle exécutée"}</h2><p className="mb-3 text-center text-brume">{num(t.qty, 8)} {a.name} à {price(t.fill_price, t.currency)}</p>
      <Stats><Stat label={t.side === "buy" ? "Montant investi" : "Montant reçu avant frais"}>{eur(t.notional_eur)}</Stat><Stat label="Frais">{eur(t.fee_eur)}</Stat><Stat label="Coût du slippage">{eur(t.slippage_eur)}</Stat>{t.realized_pnl_eur != null && <Stat label="Résultat net">{eur(t.realized_pnl_eur, true)}</Stat>}</Stats>
      <div className="mt-5 flex justify-center gap-3"><Link to="/portefeuille" className="inline-flex min-h-11 items-center nacre reflet rounded-full px-5 font-semibold text-nuit">Voir le portefeuille</Link><Button onClick={() => go.reset()}>Nouvel ordre</Button></div></div>;
  }
  const err = go.error as ApiError | null;
  return (
    <div className="lg:grid lg:grid-cols-2 lg:gap-12">
      <div>
        <div className="mb-3"><Link to={`/actif/${sym(a.symbol)}`} className="text-[18px] font-semibold">{a.name}</Link><p className="chiffre text-[22px]">{quote ? price(quote.price, quote.currency) : "Aucun prix"}</p><p className="text-[13px]"><QuoteStatus q={quote} long /></p></div>
        <Segmented label="Sens" value={side} onChange={(v) => { setSide(v); go.reset(); }} options={a.position ? [["buy", "Acheter"], ["sell", "Vendre"]] : [["buy", "Acheter"]]} />
        <div className="mt-3">{buy ? <>
          <Field label="Montant" suffix="€" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} error={bad === "Indiquez un montant" ? bad : null} hint={`${eur(cash)} disponibles. Quantité fractionnée acceptée.`} />
          <div className="-mt-2 mb-4 flex gap-2">{[0.05, 0.1, 0.2].map((f) => <Button key={f} className="flex-1" onClick={() => setAmount(String(Math.floor((pf.data?.equity ?? 0) * f)))} aria-label={`${share(f)} du capital`}>{share(f)}</Button>)}</div>
          <div className="grid grid-cols-2 gap-3"><Field label="Stop Loss" suffix="%" inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} error={bad?.startsWith("Le stop") ? bad : null} hint={sl && ref ? `à ${price(ref * (1 - sl / 100))}` : "Aucun stop"} /><Field label="Take Profit" suffix="%" inputMode="decimal" value={take} placeholder="Aucun" onChange={(e) => setTake(e.target.value)} error={bad?.startsWith("L'objectif") ? bad : null} hint={tp && ref ? `à ${price(ref * (1 + tp / 100))}` : "Aucun objectif"} /></div>
          {a.position?.managed_by === "auto" && <Notice>Cette position est gérée par l'IA. Un achat manuel vous en rend la gestion.</Notice>}</>
          : <div className="mb-5"><p className="mb-1 text-[14px] text-brume">Part de la position à vendre</p><Segmented label="Part" value={fraction} onChange={setFraction} options={[["0.25", "25 %"], ["0.5", "50 %"], ["0.75", "75 %"], ["1", "Tout"]]} /></div>}</div>
      </div>
      <div>
        <Section title="Contrôle du risque" aside={pv.data && <button type="button" className="min-h-11 text-[14px] text-perle" onClick={() => setFull(!full)}>{full ? "Masquer le détail" : "Voir les contrôles"}</button>}>
          {bad ? <p className="py-3 text-brume">{bad} pour voir le coût et les contrôles.</p> : pv.error ? <div className="pt-3"><Failure error={pv.error} retry={() => pv.refetch()} /></div> : !pv.data ? <p className="py-3 text-brume">Calcul du coût et des risques</p> : <>
            <Stats><Stat label="Prix d'exécution estimé">{price(pv.data.fill_price, pv.data.currency)}</Stat>{pv.data.qty != null && <Stat label="Quantité">{num(pv.data.qty, 6)}</Stat>}<Stat label="Montant">{eur(pv.data.amount_eur)}</Stat><Stat label="Frais">{eur(pv.data.fee_eur)}</Stat></Stats>
            <p className="mb-2 text-[13px] text-brume">Prix {pv.data.realtime ? "en direct" : "différé"} de {PROVIDERS[pv.data.provider]}, {dateTime(pv.data.as_of)}.</p>
            {!pv.data.approved && <p className="mb-1 font-medium text-corail">Cet ordre serait refusé</p>}
            <Checks items={pv.data.checks} all={full} /></>}
        </Section>
        {err && <div><Notice kind="bad">{err.message}</Notice></div>}
        <Button kind={buy ? "main" : "danger"} className="w-full" disabled={!!bad || !pv.data?.approved} busy={go.isPending} onClick={() => go.mutate()}>{buy ? `Acheter pour ${eur(amt)}` : fraction === "1" ? "Vendre toute la position" : `Vendre ${share(Number(fraction))} de la position`}</Button>
        <p className="mt-2 text-center text-[13px] text-brume">Ordre virtuel. Aucun argent réel n'est engagé.</p>
      </div>
    </div>
  );
}
