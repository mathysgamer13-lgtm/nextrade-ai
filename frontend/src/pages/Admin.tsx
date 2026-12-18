import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Gift } from "lucide-react";
import { useState } from "react";
import { api, del, post, put } from "../lib/api";
import { date, eur } from "../lib/format";
import { KEYS, type Plans, type TierKey } from "./Abonnement";
import { Cercle } from "../ui/scenes";
import { Roll } from "../ui/motion";
import { Button, Empty, Field, Notice, Page, Query, Section, Segmented, Select, Sheet, Stat, Stats, Toggle, cx, useToast } from "../ui/kit";

interface Row { id: number; email: string; name: string; owner: boolean; plan: string; until: string | null; source: string; active: boolean; last_login_at: string | null }
interface Data { plans: Plans; payments: boolean; webhook: string; env: string[]; members: Row[]; gifts: { email: string; plan: TierKey; months: number; note: string }[]; stats: { members: number; paying: number; trial: number; gift: number; monthly_eur: number } }
const SOURCE: Record<string, string> = { essai: "essai", stripe: "payé", cadeau: "offert" };

export default function Admin() {
  const qc = useQueryClient(), toast = useToast();
  const q = useQuery({ queryKey: ["admin"], queryFn: () => api<Data>("/admin") });
  const [gift, setGift] = useState<{ email: string } | null>(null), [cut, setCut] = useState<Row | null>(null), [filter, setFilter] = useState("all");
  const opt = (ok?: string) => ({ onSuccess: (r: unknown) => { qc.invalidateQueries({ queryKey: ["admin"] }); toast((r as { message?: string })?.message ?? ok ?? "Enregistré"); }, onError: (e: Error) => toast(e.message, true) });
  const revoke = useMutation({ mutationFn: (r: Row) => post(`/admin/members/${r.id}/revoke`), ...opt("Accès retiré"), onSettled: () => setCut(null) });
  const ungive = useMutation({ mutationFn: (e: string) => del(`/admin/gifts/${encodeURIComponent(e)}`), ...opt("Cadeau annulé") });
  return (
    <Page title="Administration" scene={<Cercle names={(q.data?.members ?? []).map((m) => m.name || m.email)} />} aside={<Button kind="main" onClick={() => setGift({ email: "" })}><Gift size={18} />Offrir</Button>}>
      <Query q={q}>{(d) => { const ms = d.members.filter((m) => !m.owner && (filter === "all" || (filter === "off" ? !m.active : m.active && m.source === filter))); return <>
        <Stats className="mb-6"><Stat label="Revenu mensuel"><Roll text={eur(d.stats.monthly_eur)} /></Stat><Stat label="Abonnés payants">{d.stats.paying}</Stat><Stat label="En essai">{d.stats.trial}</Stat><Stat label="Mois offerts">{d.stats.gift}</Stat><Stat label="Membres">{d.stats.members}</Stat></Stats>
        {!d.payments && <Stripe webhook={d.webhook} env={d.env} />}
        <div className="lg:grid lg:grid-cols-[3fr_2fr] lg:gap-12"><div>
          <Section title="Membres">
            <Segmented label="Filtre" value={filter} onChange={setFilter} options={[["all", "Tous"], ["stripe", "Payants"], ["essai", "Essai"], ["cadeau", "Offerts"], ["off", "Sans accès"]]} />
            {ms.length ? ms.map((m) => <div key={m.id} className="filet flex items-center gap-3 border-b py-3">
              <div className="min-w-0 flex-1"><p className="truncate">{m.name || m.email}</p><p className="truncate text-[13px] text-brume">{m.name && m.email + ", "}{m.active ? <span className="text-papier">{d.plans[m.plan as TierKey]?.name} {SOURCE[m.source]} jusqu'au {date(m.until)}</span> : "lecture seule"}</p></div>
              <Button kind="outline" className="px-3.5!" aria-label={`Offrir des mois à ${m.email}`} onClick={() => setGift({ email: m.email })}><Gift size={17} /></Button>
              {m.active && <Button kind="text" className="text-corail!" onClick={() => setCut(m)}>Retirer</Button>}</div>) : <Empty>Personne dans cette catégorie.</Empty>}
          </Section>
          <Section title="Mois offerts en attente d'inscription">{d.gifts.length ? d.gifts.map((g) => <div key={g.email} className="filet flex items-center justify-between gap-3 border-b py-3"><span className="min-w-0"><span className="block truncate">{g.email}</span><span className="text-[13px] text-brume">{g.months} mois {d.plans[g.plan].name}{g.note && `, ${g.note}`}</span></span><Button kind="text" onClick={() => ungive.mutate(g.email)}>Annuler</Button></div>) : <Empty>Offrez des mois à une adresse : ils s'appliqueront dès que la personne crée son compte.</Empty>}</Section>
        </div><div>
          <Formules plans={d.plans} />
          <Editeur />
        </div></div>
      </>; }}</Query>
      {gift && q.data && <Offrir email={gift.email} plans={q.data.plans} onClose={() => setGift(null)} />}
      {cut && <Sheet title={`Retirer l'accès de ${cut.email}`} onClose={() => setCut(null)}><p className="mb-4 text-brume">Son compte passe aussitôt en lecture seule.{cut.source === "stripe" && " Son abonnement Stripe est annulé : il ne sera plus prélevé, et le mois en cours n'est pas remboursé automatiquement."}</p><div className="flex gap-3"><Button className="flex-1" onClick={() => setCut(null)}>Garder</Button><Button kind="danger" className="flex-1" busy={revoke.isPending} onClick={() => revoke.mutate(cut)}>Retirer</Button></div></Sheet>}
    </Page>
  );
}

function Offrir({ email, plans, onClose }: { email: string; plans: Plans; onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const [f, setF] = useState({ email, plan: "pro" as TierKey, months: "1", note: "" });
  const go = useMutation({ mutationFn: () => post<{ message: string }>("/admin/gifts", { ...f, months: Number(f.months) }), onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["admin"] }); toast(r.message); onClose(); } });
  return (
    <Sheet title="Offrir des mois" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); go.mutate(); }}>
        <Field label="Adresse e-mail" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} placeholder="prenom@gmail.com" autoCapitalize="none" hint="Elle n'a pas besoin d'avoir déjà un compte." />
        <Select label="Formule" value={f.plan} onChange={(e) => setF({ ...f, plan: e.target.value as TierKey })}>{KEYS.map((k) => <option key={k} value={k}>{plans[k].name}</option>)}</Select>
        <p className="mb-1.5 text-[14px] text-brume">Durée</p>
        <Segmented label="Durée" value={f.months} onChange={(v) => setF({ ...f, months: v })} options={[["1", "1 mois"], ["3", "3 mois"], ["6", "6 mois"], ["12", "1 an"], ["120", "10 ans"]]} />
        <div className="mt-4"><Field label="Note pour vous (facultatif)" value={f.note} maxLength={120} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Mon frère" /></div>
        {go.error && <Notice kind="bad">{go.error.message}</Notice>}
        <Button type="submit" kind="main" className="w-full" busy={go.isPending}>Offrir {f.months === "120" ? "10 ans" : f.months === "12" ? "1 an" : `${f.months} mois`} de {plans[f.plan].name}</Button>
      </form>
    </Sheet>
  );
}

function Formules({ plans }: { plans: Plans }) {
  const qc = useQueryClient(), toast = useToast();
  const [p, setP] = useState(plans);
  const dirty = JSON.stringify(p) !== JSON.stringify(plans);
  const save = useMutation({ mutationFn: () => put("/admin/plans", p), onSuccess: () => { qc.invalidateQueries({ queryKey: ["admin"] }); qc.invalidateQueries({ queryKey: ["billing"] }); toast("Formules enregistrées"); }, onError: (e: Error) => toast(e.message, true) });
  const n = (v: string) => Number(v.replace(",", "."));
  return (
    <Section title="Formules">
      <p className="py-3 text-[14px] text-brume">Un nouveau prix vaut pour les nouveaux abonnements. Ceux en cours gardent leur prix jusqu'à ce qu'ils changent de formule.</p>
      {KEYS.map((k) => { const t = p[k], set = (x: Partial<typeof t>) => setP({ ...p, [k]: { ...t, ...x } }); return (
        <div key={k} className="filet mb-4 border-b pb-2">
          <div className="grid grid-cols-[1fr_7rem] gap-3"><Field label="Nom" value={t.name} maxLength={30} onChange={(e) => set({ name: e.target.value })} /><Field label="Prix par mois" suffix="€" inputMode="decimal" value={String(t.price_eur).replace(".", ",")} onChange={(e) => set({ price_eur: n(e.target.value) })} /></div>
          <Field label="Messages à l'IA par jour" inputMode="numeric" value={String(t.messages)} onChange={(e) => set({ messages: n(e.target.value) })} />
          <Toggle label="Backtesting" checked={t.backtest} onChange={(v) => set({ backtest: v })} /><Toggle label="Capital de départ au choix" checked={t.capital} onChange={(v) => set({ capital: v })} />
        </div>); })}
      <Field label="Jours d'essai gratuit pour un nouveau compte" inputMode="numeric" value={String(p.trial_days)} onChange={(e) => setP({ ...p, trial_days: n(e.target.value) })} hint="Formule Pro, une seule fois par adresse. 0 pour aucun essai." />
      <Button kind="main" className={cx("w-full", !dirty && "invisible")} busy={save.isPending} onClick={() => save.mutate()}>Enregistrer les formules</Button>
    </Section>
  );
}

function Stripe({ webhook, env }: { webhook: string; env: string[] }) {
  const toast = useToast();
  return (
    <Notice kind="warn">
      <p className="mb-2 font-medium">Le paiement n'est pas encore branché</p>
      <p className="mb-3 text-brume">En attendant, seuls l'essai gratuit et les mois que vous offrez donnent accès.</p>
      <ol className="list-decimal space-y-2.5 pl-4">
        <li>Créez un compte sur stripe.com et renseignez votre activité. Pour vendre en France, il faut un statut, par exemple micro-entreprise.</li>
        <li>Dans Développeurs, puis Webhooks, ajoutez cette adresse avec les événements checkout.session.completed, customer.subscription.updated, customer.subscription.deleted et invoice.paid :
          <button type="button" className="mt-1 flex min-h-11 w-full items-center justify-between gap-3 rounded-2xl bg-nuit px-3.5 text-left" onClick={() => navigator.clipboard.writeText(webhook).then(() => toast("Copié"))}><span className="chiffre break-all">{webhook}</span><Copy size={17} className="shrink-0 text-perle" aria-label="Copier" /></button></li>
        <li>Dans Paramètres, puis Portail client, enregistrez la configuration pour que vos abonnés puissent résilier seuls.</li>
        <li>Sur Render, page Environment, ajoutez <span className="chiffre">{env[0]}</span> (la clé secrète) et <span className="chiffre">{env[1]}</span> (le secret du webhook, qui commence par whsec_).</li>
      </ol>
    </Notice>
  );
}

interface Legal { name: string; status: string; siret: string; address: string; email: string; mediator: string }
const FIELDS: [keyof Legal, string, string][] = [["name", "Nom et prénom, ou nom de la société", ""], ["status", "Statut", "Entrepreneur individuel (micro-entreprise)"], ["siret", "Numéro SIRET", ""],
  ["address", "Adresse (une domiciliation est possible)", ""], ["email", "Adresse e-mail de contact", ""], ["mediator", "Médiateur de la consommation (nom et site)", ""]];
/** Mentions légales : obligatoires pour vendre en ligne. Elles apparaissent dans les pages Conditions et Mentions légales. */
function Editeur() {
  const qc = useQueryClient(), toast = useToast();
  const q = useQuery({ queryKey: ["legal"], queryFn: () => api<Legal>("/admin/legal") });
  const [f, setF] = useState<Legal | null>(null);
  const save = useMutation({ mutationFn: () => put("/admin/legal", f), onSuccess: () => { qc.invalidateQueries({ queryKey: ["legal"] }); setF(null); toast("Mentions légales enregistrées"); }, onError: (e: Error) => toast(e.message, true) });
  const v = f ?? q.data;
  if (!v) return null;
  const missing = FIELDS.filter(([k]) => !v[k]).length;
  return (
    <Section title="Mentions légales">
      <p className="py-3 text-[14px] text-brume">{missing ? `Encore ${missing} information${missing > 1 ? "s" : ""} à remplir : elles sont obligatoires avant de vendre le moindre abonnement.` : "Complètes."} Elles s'affichent dans les <a className="text-perle underline" href="/api/legal/cgu" target="_blank">conditions</a> et les <a className="text-perle underline" href="/api/legal/mentions" target="_blank">mentions légales</a>.</p>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        {FIELDS.map(([k, label, ph]) => <Field key={k} label={label} placeholder={ph} value={v[k]} maxLength={k === "address" || k === "mediator" ? 200 : 120} onChange={(e) => setF({ ...v, [k]: e.target.value })} />)}
        <Button type="submit" kind="main" className={cx("w-full", !f && "invisible")} busy={save.isPending}>Enregistrer</Button>
      </form>
    </Section>
  );
}
