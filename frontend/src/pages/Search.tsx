import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Asset } from "../lib/types";
import { Trame } from "../ui/scenes";
import { AssetRow, Empty, Field, Notice, Page, Query } from "../ui/kit";

export function useSearch(text: string) {
  const [q, setQ] = useState(text);
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 350); return () => clearTimeout(t); }, [text]);
  return { term: q, query: useQuery({ queryKey: ["search", q], enabled: q.length > 0, queryFn: () => api<{ items: Asset[]; provider_error: string | null }>("/search?q=" + encodeURIComponent(q)), staleTime: 60_000 }) };
}
export default function SearchPage() {
  const [text, setText] = useState("");
  const { term, query } = useSearch(text);
  return (
    <Page title="Recherche" scene={<Trame beat={text} />}>
      <Field label="Nom ou symbole" type="search" autoFocus autoCapitalize="none" autoCorrect="off" maxLength={40} placeholder="Airbus, BTC, or, CAC 40" value={text} onChange={(e) => setText(e.target.value)} />
      {!term ? <Empty>Actions et ETF du monde entier, cryptomonnaies, devises, matières premières et indices. Un actif trouvé ici rejoint ceux que l'IA analyse.</Empty>
        : <Query q={query}>{(d) => <>{d.provider_error && <Notice kind="warn">Recherche limitée aux actifs déjà connus : {d.provider_error}</Notice>}
          {d.items.length ? <div key={term} className="cascade">{d.items.map((a) => <AssetRow key={a.symbol} a={a} />)}</div> : <Empty>Aucun résultat pour « {term} ». Essayez le symbole exact, par exemple MC.PA pour LVMH à Paris.</Empty>}</>}</Query>}
    </Page>
  );
}
