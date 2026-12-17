import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { Link } from "react-router";
import { api, post } from "../lib/api";
import { dateTime } from "../lib/format";
import { Ondes } from "../ui/scenes";
import { Empty, Page, Query, cx } from "../ui/kit";

interface N { id: number; at: string; title: string; body: string; url: string; read: boolean }
export default function Notifications() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["notifications"], queryFn: () => api<{ unread: number; items: N[] }>("/notifications?limit=50") });
  useEffect(() => { if (q.data?.unread) return () => { post("/notifications/read").then(() => qc.invalidateQueries({ queryKey: ["notifications"] })).catch(() => {}); }; }, [q.data?.unread, qc]);
  return <Page title="Notifications" scene={<Ondes n={q.data?.unread ?? 0} />} aside={<Link to="/parametres" className="flex min-h-11 items-center text-perle">Réglages</Link>}><Query q={q}>{(d) => d.items.length ? <div className="cascade max-w-3xl">{d.items.map((n) => <Link key={n.id} to={n.url} className="filet flex gap-3 border-b py-3 active:bg-encre"><span aria-label={n.read ? undefined : "Non lue"} className={cx("mt-2 size-2 shrink-0 rounded-full", !n.read && "nacre")} /><span><span className="block">{n.title}</span><span className="block text-[14px] text-brume">{n.body}</span><time className="text-[13px] text-brume">{dateTime(n.at)}</time></span></Link>)}</div> : <Empty>Aucune alerte. Achats, ventes, stops et incidents apparaîtront ici.</Empty>}</Query></Page>;
}
