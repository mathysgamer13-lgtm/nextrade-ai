import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, put, sym } from "../lib/api";
import { STRATS, ago, date, dateTime, eur, num, pct, price, share } from "../lib/format";
import { useLivePortfolio, useQuote } from "../lib/live";
import type { Portfolio, Position } from "../lib/types";
import { Flash, Roll, useGlide } from "../ui/motion";
import { Button, Empty, Field, Notice, Page, Query, QuoteStatus, Section, Segmented, Sheet, Stat, Stats, Toggle, cx, tone, useToast } from "../ui/kit";

export function PositionRow({ p, onOpen }: { p: Position; onOpen?: () => void }) {
  const q = useQuote(p.symbol, p.quote, p.market === "crypto" ? "binance" : "yahoo");
  const body = <><span className="min-w-0 flex-1 text-left"><span className="block truncate">{p.name}</span><span className="block truncate text-[13px] text-brume">{p.managed_by === "auto" ? "IA" : "Manuel"}, <QuoteStatus q={q} /></span></span>
    <span className="chiffre shrink-0 text-right"><Flash value={Math.round(p.value * 100)} className="block">{eur(p.value)}</Flash><span className={cx("block text-[14px]", tone(p.pnl))}>{eur(p.pnl, true)} ({pct(p.pnl_pct)})</span></span></>;
  const c = "filet flex min-h-15 w-full items-center gap-3 border-b py-2.5 active:bg-encre";
  return onOpen ? <button type="button" onClick={onOpen} className={c}>{body}</button> : <Link to={`/actif/${sym(p.symbol)}`} className={c}>{body}</Link>;
}
export default function PortfolioPage() {
  const q = useQuery({ queryKey: ["portfolio"], queryFn: () => api<Portfolio>("/portfolio"), refetchInterval: 30_000 });
  return (
    <Page title="Portefeuille" aside={<Link to="/ordre" className="flex min-h-11 items-center font-medium text-emeraude">Nouvel ordre</Link>}>
      <Query q={q}>{(p) => <Body base={p} />}</Query>
    </Page>
  );
}
function Body({ base }: { base: Portfolio }) {
  const [open, setOpen] = useState<string | null>(null), [sort, setSort] = useState<"value" | "gain" | "loss">("value");
  const p = useLivePortfolio(base);
  const sel = p.positions.find((x) => x.symbol === open);
  const rows = [...p.positions].sort((a, b) => sort === "value" ? b.cost - a.cost : sort === "gain" ? b.pnl_pct - a.pnl_pct : a.pnl_pct - b.pnl_pct);
  const list = useGlide<HTMLDivElement>(rows.map((x) => x.symbol).join());
        return <>
          <Stats className="mb-6">
            <Stat label="Valeur totale"><Roll text={eur(p.equity)} /></Stat><Stat label="Disponible">{eur(p.cash)}</Stat><Stat label="Investi">{eur(p.exposure)}</Stat><Stat label="Rendement total" tone={tone(p.total_return)}>{pct(p.total_return)}</Stat>
            <Stat label="Gains réalisés" tone={tone(p.realized)}>{eur(p.realized, true)}</Stat><Stat label="Gains latents" tone={tone(p.unrealized)}>{eur(p.unrealized, true)}</Stat><Stat label="Frais payés">{eur(p.fees)}</Stat><Stat label="Recul depuis le plus haut" tone={tone(p.drawdown)}>{pct(p.drawdown)}</Stat>
          </Stats>
          <Section title={p.positions.length ? `Positions (${p.positions.length})` : "Positions"}>
            {p.positions.length ? <><div className="filet flex h-2 gap-px overflow-hidden rounded" aria-hidden>{p.positions.map((x) => <span key={x.symbol} style={{ width: `${x.weight * 100}%` }} className={x.managed_by === "auto" ? "bg-emeraude" : "bg-brume"} />)}<span className="flex-1 bg-relief" /></div>
              <ul className="mt-2 flex flex-wrap gap-x-4 text-[13px] text-brume">{[["bg-emeraude", "Géré par l'IA"], ["bg-brume", "Géré à la main"], ["bg-relief", "Disponible"]].map(([c, l]) => <li key={l} className="flex items-center gap-1.5"><i className={cx("size-2.5 rounded-sm", c)} />{l}</li>)}</ul>
              {rows.length > 1 && <Segmented label="Trier" value={sort} onChange={setSort} options={[["value", "Par montant"], ["gain", "Meilleures"], ["loss", "Moins bonnes"]]} />}
              <div ref={list}>{rows.map((x) => <div key={x.symbol} data-k={x.symbol}><PositionRow p={x} onOpen={() => setOpen(x.symbol)} /></div>)}</div></> : <Empty action={<Link to="/marches?tri=score" className="text-emeraude">Voir les opportunités</Link>}>Aucune position ouverte.</Empty>}
          </Section>
          <Section title="Bilan des ventes">{p.stats.closed ? <Stats><Stat label="Ventes">{p.stats.closed}</Stat><Stat label="Taux de réussite">{share(p.stats.win_rate)}</Stat><Stat label="Profit factor">{num(p.stats.profit_factor)}</Stat><Stat label="Gains de l'IA" tone={tone(p.stats.realized_auto)}>{eur(p.stats.realized_auto, true)}</Stat><Stat label="Vos gains" tone={tone(p.stats.realized_manual)}>{eur(p.stats.realized_manual, true)}</Stat></Stats> : <Empty>Le bilan apparaîtra après la première vente.</Empty>}</Section>
          <p className="text-[13px] text-brume">Portefeuille virtuel ouvert le {date(p.since)} avec {eur(p.initial)}.</p>
          {sel && <PositionSheet key={sel.symbol} p={sel} onClose={() => setOpen(null)} />}
        </>;
}
const parse = (s: string) => s.trim() === "" ? null : Number(s.replace(",", ".").replace(/\s/g, ""));
function PositionSheet({ p, onClose }: { p: Position; onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const txt = (x: number | null) => x == null ? "" : String(Number(x.toPrecision(7))).replace(".", ",");
  const [stop, setStop] = useState(txt(p.stop_loss)), [take, setTake] = useState(txt(p.take_profit)), [auto, setAuto] = useState(p.managed_by === "auto");
  const s = parse(stop), t = parse(take);
  const es = s != null && !(s > 0 && s < p.price) ? "Le stop doit être inférieur au prix actuel" : null, et = t != null && !(t > p.price) ? "L'objectif doit être supérieur au prix actuel" : null;
  const save = useMutation({ mutationFn: () => put(`/positions/${sym(p.symbol)}/protection`, { stop_loss: s, take_profit: t, managed_by: auto ? "auto" : "manual" }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["portfolio"] }); toast("Position enregistrée"); onClose(); } });
  return (
    <Sheet title={p.name} onClose={onClose}>
      <Stats className="pt-0"><Stat label="Quantité">{num(p.qty, 6)}</Stat><Stat label="Prix moyen">{price(p.avg_price, p.currency)}</Stat><Stat label="Prix actuel">{price(p.price, p.currency)}</Stat><Stat label="Investi, frais compris">{eur(p.cost)}</Stat><Stat label="Poids">{share(p.weight)}</Stat>{p.strategy && <Stat label="Stratégie">{STRATS[p.strategy] ?? p.strategy}</Stat>}</Stats>
      {save.error && <Notice kind="bad">{save.error.message}</Notice>}
      <Field label={`Stop Loss (${p.currency})`} inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} error={es} hint={s ? `Vente si le cours perd encore ${share(1 - s / p.price)}` : "Aucun stop : la perte n'est pas limitée"} />
      <Field label={`Take Profit (${p.currency})`} inputMode="decimal" value={take} onChange={(e) => setTake(e.target.value)} error={et} hint={t ? `Vente si le cours gagne encore ${share(t / p.price - 1)}` : "Aucun objectif"} />
      <Toggle label="Confier cette position à l'IA" detail="L'IA pourra la vendre lorsque son signal prendra fin" checked={auto} onChange={setAuto} disabled={!p.strategy} />
      {!p.strategy && <p className="mt-1 text-[13px] text-brume">Réservé aux positions ouvertes par une stratégie de l'IA.</p>}
      <p className="my-4 text-[13px] text-brume">Ouverte le {dateTime(p.opened_at)}. Seuils vérifiés par le serveur {ago(p.protected_until)}.</p>
      <div className="flex gap-3"><Link to={`/ordre?symbole=${sym(p.symbol)}&sens=sell`} className="inline-flex min-h-11 flex-1 items-center justify-center rounded-lg bg-relief">Vendre</Link><Button kind="main" className="flex-1" disabled={!!es || !!et} busy={save.isPending} onClick={() => save.mutate()}>Enregistrer</Button></div>
    </Sheet>
  );
}
