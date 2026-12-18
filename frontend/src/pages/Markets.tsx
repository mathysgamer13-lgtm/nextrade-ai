import { Bourses } from "../ui/Bourses";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api } from "../lib/api";
import { MARKETS } from "../lib/format";
import type { Asset, Market } from "../lib/types";
import { Maree } from "../ui/scenes";
import { AssetRow, Button, Empty, Page, Query, Segmented } from "../ui/kit";

type Tab = Market | "all" | "fav";
export default function Markets() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("marche") ?? "all") as Tab, sort = params.get("tri") ?? "turnover";
  const [n, setN] = useState(50);
  const go = (k: string, v: string) => { setN(50); params.set(k, v); setParams(params, { replace: true }); };
  const qs = `sort=${sort}&limit=${n}` + (tab === "fav" ? "&favorites=true" : tab === "all" ? "" : `&market=${tab}`);
  const q = useQuery({ queryKey: ["assets", qs], queryFn: () => api<{ items: Asset[]; total: number }>("/assets?" + qs), placeholderData: keepPreviousData, refetchInterval: 45_000 });
  return (
    <Page title="Marchés" scene={<Maree items={(q.data?.items ?? []).filter((a) => a.quote?.change != null).slice(0, 48).map((a) => ({ s: a.symbol, v: a.quote!.change! }))} />} aside={<Link to="/recherche" aria-label="Rechercher un actif" className="-mr-2 grid size-11 place-items-center text-perle"><Search size={22} /></Link>}>
      <Bourses />
      <Segmented<Tab> label="Marché" value={tab} onChange={(v) => go("marche", v)} options={[["all", "Tous"], ["fav", "Favoris"], ...(Object.entries(MARKETS) as [Tab, string][])]} />
      <Segmented label="Classement" value={sort} onChange={(v) => go("tri", v)} options={[["turnover", "Volume"], ["score", "Score IA"], ["change", "Hausses"], ["loss", "Baisses"], ["name", "Nom"]]} />
      <div className="mt-2"><Query q={q} rows={9}>{(d) => d.items.length ? <div key={sort + tab} className="cascade">
        {d.items.map((a) => <AssetRow key={a.symbol} a={a} showScore={sort === "score"} />)}
        <p className="py-4 text-[13px] text-brume">{d.items.length} actifs sur {d.total}. La liste s'agrandit d'elle-même : le moteur parcourt de nouvelles places chaque heure.</p>
        {d.items.length < d.total && n < 200 && <Button onClick={() => setN(n + 50)} busy={q.isFetching}>Afficher plus</Button>}
      </div> : <Empty action={tab === "fav" && <Link to="/recherche" className="text-perle">Rechercher un actif</Link>}>{tab === "fav" ? "Ajoutez un favori depuis la fiche d'un actif : il sera analysé en priorité." : "Aucun actif ne correspond encore à ce classement. Il se remplit au fil des cycles d'analyse."}</Empty>}</Query></div>
    </Page>
  );
}
