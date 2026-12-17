import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { useState } from "react";
import { api, del, post, put } from "../lib/api";
import { ago, date } from "../lib/format";
import { Cercle } from "../ui/scenes";
import { Button, Empty, Field, Notice, Page, Query, Section, Sheet, Toggle, useToast } from "../ui/kit";

interface Member { id: number; email: string; name: string; role: string; google: boolean; created_at: string; last_login_at: string | null; ai_enabled: boolean }
interface Data { google_enabled: boolean; redirect_uri: string; origin: string; access: { open: boolean; max_members: number }; members: Member[]; invitations: { email: string; created_at: string }[] }

export default function Comptes() {
  const qc = useQueryClient(), toast = useToast();
  const q = useQuery({ queryKey: ["members"], queryFn: () => api<Data>("/members") });
  const [email, setEmail] = useState(""), [gone, setGone] = useState<Member | null>(null);
  const opt = (ok: string) => ({ onSuccess: () => { qc.invalidateQueries({ queryKey: ["members"] }); toast(ok); }, onError: (e: Error) => toast(e.message, true) });
  const invite = useMutation({ mutationFn: () => post("/members/invitations", { email }), ...opt("Invitation enregistrée"), onSettled: () => setEmail("") });
  const revoke = useMutation({ mutationFn: (e: string) => post("/members/invitations/revoke", { email: e }), ...opt("Invitation retirée") });
  const access = useMutation({ mutationFn: (a: Data["access"]) => put("/members/access", a), ...opt("Accès enregistré") });
  const remove = useMutation({ mutationFn: (m: Member) => del(`/members/${m.id}`), ...opt("Compte supprimé"), onSettled: () => setGone(null) });
  const link = async (url: string) => { const data = { title: "NEXTRADE AI", url }; if (navigator.share) return navigator.share(data).catch(() => {}); await navigator.clipboard.writeText(url); toast("Adresse copiée"); };
  return (
    <Page title="Comptes" scene={<Cercle names={(q.data?.members ?? []).map((m) => m.name || m.email)} />}>
      <Query q={q}>{(d) => <div className="lg:grid lg:grid-cols-2 lg:gap-12"><div>
        {!d.google_enabled && <Setup d={d} />}
        <Section title="Inviter quelqu'un">
          <p className="max-w-prose py-3 text-[14px] text-brume">Chaque personne a son propre capital virtuel de 1 000 €, ses positions et ses réglages. Dans l'application, personne ne voit ceux des autres, vous compris.</p>
          <form onSubmit={(e) => { e.preventDefault(); invite.mutate(); }}><Field label="Son adresse Google" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="prenom@gmail.com" autoCapitalize="none" /><Button type="submit" kind="main" busy={invite.isPending}>Autoriser cette adresse</Button></form>
          <p className="mt-3 text-[14px] text-brume">Aucun message n'est envoyé : donnez-lui ensuite l'adresse du site. <button type="button" className="text-perle" onClick={() => link(d.origin)}>Partager l'adresse</button></p>
        </Section>
        <Section title="Accès"><Toggle label="Ouvrir à tous" detail={`Toute personne ayant l'adresse du site pourra créer un compte avec Google, jusqu'à ${d.access.max_members} membres`} checked={d.access.open} disabled={access.isPending} onChange={(open) => access.mutate({ ...d.access, open })} /></Section>
      </div><div>
        <Section title={`Membres (${d.members.length})`}>{d.members.map((m) => <div key={m.id} className="filet flex items-center justify-between gap-3 border-b py-3"><div className="min-w-0"><p className="truncate">{m.name || m.email}{m.role === "owner" && <span className="text-brume"> (vous)</span>}</p><p className="truncate text-[13px] text-brume">{m.name ? m.email + ", " : ""}{m.last_login_at ? `connexion ${ago(m.last_login_at)}` : `depuis le ${date(m.created_at)}`}, IA {m.ai_enabled ? "active" : "suspendue"}</p></div>{m.role !== "owner" && <Button kind="outline" onClick={() => setGone(m)}>Retirer</Button>}</div>)}</Section>
        <Section title="Invitations en attente">{d.invitations.length ? d.invitations.map((i) => <div key={i.email} className="filet flex items-center justify-between gap-3 border-b py-2"><span className="truncate">{i.email}</span><Button kind="text" onClick={() => revoke.mutate(i.email)}>Annuler</Button></div>) : <Empty>Aucune invitation en attente.</Empty>}</Section>
      </div></div>}</Query>
      {gone && <Sheet title={`Retirer ${gone.name || gone.email}`} onClose={() => setGone(null)}><p className="mb-4 text-brume">Son compte, ses positions, ses transactions et ses réglages seront effacés, sans retour possible.</p><div className="flex gap-3"><Button className="flex-1" onClick={() => setGone(null)}>Annuler</Button><Button kind="danger" className="flex-1" busy={remove.isPending} onClick={() => remove.mutate(gone)}>Effacer ce compte</Button></div></Sheet>}
    </Page>
  );
}
function Setup({ d }: { d: Data }) {
  const toast = useToast();
  const Copied = ({ v }: { v: string }) => <button type="button" className="mt-1 flex min-h-11 w-full items-center justify-between gap-3 rounded-2xl bg-nuit px-3.5 text-left" onClick={() => navigator.clipboard.writeText(v).then(() => toast("Copié"), () => toast("Copie impossible : sélectionnez le texte", true))}><span className="chiffre break-all">{v}</span><Copy size={17} className="shrink-0 text-perle" aria-label="Copier" /></button>;
  return (
    <Notice kind="warn">
      <p className="mb-2 font-medium">La connexion avec Google n'est pas encore branchée</p>
      <p className="mb-3 text-brume">Le bouton apparaîtra sur l'écran de connexion dès que le serveur aura ses deux clés Google.</p>
      <ol className="list-decimal space-y-3 pl-4">
        <li>Sur console.cloud.google.com, créez un projet puis un identifiant « ID client OAuth » de type « Application Web ».</li>
        <li>Dans « URI de redirection autorisés », collez :<Copied v={d.redirect_uri} /></li>
        <li>Sur Render, page Environment du service, ajoutez <span className="chiffre">GOOGLE_CLIENT_ID</span> et <span className="chiffre">GOOGLE_CLIENT_SECRET</span> avec les deux valeurs données par Google, puis enregistrez.</li>
      </ol>
    </Notice>
  );
}
