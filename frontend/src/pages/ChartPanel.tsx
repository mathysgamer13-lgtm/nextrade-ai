import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, sym } from "../lib/api";
import { PROVIDERS, dateTime } from "../lib/format";
import { useQuote } from "../lib/live";
import type { AssetDetail, Candles } from "../lib/types";
import { usePrefs } from "../app";
import { PriceChart, type Level } from "../ui/charts";
import { Query, Segmented } from "../ui/kit";

export default function ChartPanel({ a, height }: { a: AssetDetail; height?: number }) {
  const prefs = usePrefs();
  const [interval, setInterval] = useState<string>(prefs.chart_interval), [type, setType] = useState(prefs.chart_type), [ma, setMa] = useState(prefs.show_averages);
  const q = useQuery({ queryKey: ["candles", a.symbol, interval], queryFn: () => api<Candles>(`/assets/${sym(a.symbol)}/candles?interval=${interval}&bars=500`), refetchInterval: 120_000 });
  const live = useQuote(a.symbol, a.quote, a.provider);
  const ind = a.full_analysis?.indicators, pos = a.position;
  const levels: Level[] = [];
  if (pos) levels.push({ price: pos.avg_price, label: "Achat", color: "#f6f1eb" });
  if (pos?.stop_loss) levels.push({ price: pos.stop_loss, label: "Stop", color: "#ff8271" });
  if (pos?.take_profit) levels.push({ price: pos.take_profit, label: "Objectif", color: "#74e2b4" });
  if (!pos && ind?.support) levels.push({ price: ind.support, label: "Support", color: "#a79f99" });
  if (!pos && ind?.resistance) levels.push({ price: ind.resistance, label: "Résistance", color: "#a79f99" });
  return (
    <div>
      <div className="flex flex-wrap justify-between gap-x-4">
        <Segmented label="Intervalle" value={interval} onChange={setInterval} options={[["15m", "15 min"], ["1h", "1 h"], ["4h", "4 h"], ["1d", "1 jour"]]} />
        <div className="flex gap-1"><Segmented label="Type de graphique" value={type} onChange={setType} options={[["candles", "Bougies"], ["line", "Ligne"]]} />
          <button type="button" aria-pressed={ma} onClick={() => setMa(!ma)} className={ma ? "px-2 text-[14px] text-papier" : "px-2 text-[14px] text-brume"}>Moyennes</button></div>
      </div>
      <Query q={q} rows={6}>{(d) => <><PriceChart data={d} type={type} averages={ma} levels={levels} live={live?.price} height={height} />
        <p className="mt-2 text-[13px] text-brume">Bougies terminées uniquement, dernière ouverte le {dateTime(d.last_closed)}. Source : {PROVIDERS[d.provider] ?? d.provider}.</p></>}</Query>
    </div>
  );
}
