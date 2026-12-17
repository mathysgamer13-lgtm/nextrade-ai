import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, post, put } from "../lib/api";
import { MARKETS, dateTime } from "../lib/format";
import { currentSubscription, disablePush, enablePush, isInstalled, isIOS, pushBlocker } from "../lib/push";
import type { AllSettings, AuthState, Fee, Market, Preferences } from "../lib/types";
import { useScreens, usePrefs } from "../app";
import { Cadran } from "../ui/scenes";
import { Button, Field, Notice, Page, Query, Section, Select, Sheet, Toggle, useToast } from "../ui/kit";

const NOTIF: [string, string][] = [["opportunity", "Nouvelle opportunité détectée"], ["buy", "Achat virtuel"], ["sell", "Vente virtuelle"], ["stop_loss", "Stop Loss déclenché"], ["take_profit", "Take Profit déclenché"], ["volatility", "Forte volatilité"], ["connection", "Problème de données"], ["engine", "Arrêt ou reprise du moteur"], ["strategy", "Stratégie ou modèle validé"], ["risk", "Coupe-circuit"]];

export default function SettingsPage() {
  const qc = useQueryClient(), toast = useToast(), prefs = usePrefs(), screens = useScreens();
  useEffect(() => { const c = new URLSearchParams(location.search).get("connexion"); if (c) { toast(c === "liee" ? "Compte Google lié" : "Liaison refusée", c !== "liee"); history.replaceState(null, "", location.pathname); } }, []);
  const auth = useQuery({ queryKey: ["auth"], queryFn: () => api<AuthState>("/auth/state"), staleTime: Infinity });
  const st = useQuery({ queryKey: ["settings"], queryFn: () => api<AllSettings>("/settings") });
  const [sheet, setSheet] = useState<"password" | "reset" | "fees" | "delete" | null>(null);
  const savePrefs = useMutation({ mutationFn: (p: Preferences) => put<Preferences>("/auth/preferences", p), onSuccess: (p) => qc.setQueryData(["auth"], (o: AuthState) => ({ ...o, preferences: p })), onError: (e) => toast(e.message, true) });
  const saveNotify = useMutation({ mutationFn: (n: Record<string, boolean>) => put<Record<string, boolean>>("/settings/notify", n), onSuccess: (n) => qc.setQueryData(["settings"], (o: AllSettings) => ({ ...o, notify: n })), onError: (e) => toast(e.message, true) });
  const logout = useMutation({ mutationFn: () => post("/auth/logout"), onSuccess: () => { qc.clear(); location.assign("/"); } });
  const set = (p: Partial<Preferences>) => savePrefs.mutate({ ...prefs, ...p });
  return (
    <Page title="Paramètres" scene={<Cadran follow />}><div className="lg:grid lg:grid-cols-2 lg:gap-12"><div>
      <Section title="Notifications"><Push /><Query q={st} rows={4}>{(s) => <>{NOTIF.map(([k, l]) => <Toggle key={k} label={l} checked={s.notify[k]} disabled={saveNotify.isPending} onChange={(v) => saveNotify.mutate({ ...s.notify, [k]: v })} />)}</>}</Query></Section></div><div>
      <Section title="Affichage"><div className="pt-3"><Select label="Écran d'ouverture" value={prefs.start_page} onChange={(e) => set({ start_page: e.target.value })}>{screens.map(([p, l]) => <option key={p} value={p}>{l}</option>)}</Select>
        <Select label="Intervalle des graphiques" value={prefs.chart_interval} onChange={(e) => set({ chart_interval: e.target.value as Preferences["chart_interval"] })}><option value="15m">15 minutes</option><option value="1h">1 heure</option><option value="4h">4 heures</option><option value="1d">1 jour</option></Select>
        <Select label="Type de graphique" value={prefs.chart_type} onChange={(e) => set({ chart_type: e.target.value as Preferences["chart_type"] })}><option value="candles">Bougies</option><option value="line">Ligne</option></Select></div>
        <Toggle label="Animations" detail="À couper si l'affichage vous gêne ou si la batterie baisse vite" checked={prefs.motion} onChange={(v) => set({ motion: v })} /><Toggle label="Afficher les moyennes mobiles" checked={prefs.show_averages} onChange={(v) => set({ show_averages: v })} /><Toggle label="Masquer les montants" detail="Utile lorsque l'écran est visible par d'autres" checked={prefs.hide_amounts} onChange={(v) => set({ hide_amounts: v })} /></Section>
      <Section title="Simulation"><div className="flex flex-wrap gap-3 pt-3"><Button onClick={() => setSheet("fees")} disabled={!st.data}>Frais et slippage</Button><Button onClick={() => setSheet("reset")}>Remettre le portefeuille à zéro</Button></div></Section>
      <Section title="Compte"><p className="py-3">{auth.data?.name && <span className="block">{auth.data.name}</span>}<span className={auth.data?.name ? "text-brume" : ""}>{auth.data?.email}</span></p>
        {auth.data?.google_linked ? <p className="mb-3 text-[14px] text-brume">Connexion avec Google active.</p> : auth.data?.google_enabled && <a href="/api/auth/google/start" className="mb-3 inline-flex min-h-11 items-center rounded-full bg-papier px-5 font-semibold text-nuit">Lier mon compte Google</a>}
        <div className="flex flex-wrap gap-3">{auth.data?.has_password && <Button onClick={() => setSheet("password")}>Changer le mot de passe</Button>}{auth.data?.role === "member" && <Button kind="outline" onClick={() => setSheet("delete")}>Supprimer mon compte</Button>}<Button onClick={() => logout.mutate()} busy={logout.isPending}>Se déconnecter</Button></div></Section>
      <Audit /></div></div>
      {sheet === "password" && <Password onClose={() => setSheet(null)} />}{sheet === "delete" && <Goodbye onClose={() => setSheet(null)} />}{sheet === "reset" && <Reset onClose={() => setSheet(null)} />}{sheet === "fees" && st.data && <FeesSheet fees={st.data.fees} onClose={() => setSheet(null)} />}
    </Page>
  );
}
function Push() {
  const toast = useToast(), qc = useQueryClient();
  const q = useQuery({ queryKey: ["push"], queryFn: () => api<{ configured: boolean; devices: number }>("/push") });
  const [on, setOn] = useState(false), [busy, setBusy] = useState(false);
  useEffect(() => { currentSubscription().then((s) => setOn(!!s)); }, []);
  const block = pushBlocker();
  const act = async (f: () => Promise<unknown>, ok: string, v: boolean) => { setBusy(true); try { await f(); setOn(v); toast(ok); qc.invalidateQueries({ queryKey: ["push"] }); } catch (e) { toast((e as Error).message, true); } setBusy(false); };
  const test = async () => { setBusy(true); try { const r = await post<{ sent: number; status: string }>("/push/test"); toast(r.sent ? "Notification envoyée" : `Non envoyée : ${r.status}`, !r.sent); } catch (e) { toast((e as Error).message, true); } setBusy(false); };
  return <Query q={q} rows={1}>{(d) => <div className="pb-2 pt-3">{!d.configured ? <Notice kind="warn">Les notifications push ne sont pas configurées sur le serveur : renseignez les clés VAPID. Les alertes restent visibles dans l'application.</Notice> : block ? <Notice>{block}{isIOS && !isInstalled && " Dans Safari : Partager, puis « Sur l'écran d'accueil »."}</Notice> : <div className="flex flex-wrap items-center gap-3">{on ? <><Button busy={busy} onClick={test}>Envoyer un test</Button><Button busy={busy} onClick={() => act(disablePush, "Notifications désactivées", false)}>Désactiver sur cet appareil</Button></> : <Button kind="main" busy={busy} onClick={() => act(enablePush, "Notifications activées", true)}>Activer sur cet appareil</Button>}</div>}</div>}</Query>;
}
function Password({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const [c, setC] = useState(""), [n, setN] = useState("");
  const m = useMutation({ mutationFn: () => post("/auth/password", { current: c, new: n }), onSuccess: () => { toast("Mot de passe modifié"); onClose(); } });
  return <Sheet title="Changer le mot de passe" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>{m.error && <Notice kind="bad">{m.error.message}</Notice>}<Field label="Mot de passe actuel" type="password" autoComplete="current-password" required value={c} onChange={(e) => setC(e.target.value)} /><Field label="Nouveau mot de passe" type="password" autoComplete="new-password" required minLength={12} hint="12 caractères minimum. Vos autres appareils seront déconnectés." value={n} onChange={(e) => setN(e.target.value)} /><Button type="submit" kind="main" className="w-full" busy={m.isPending}>Changer le mot de passe</Button></form></Sheet>;
}
function Goodbye({ onClose }: { onClose: () => void }) {
  const m = useMutation({ mutationFn: () => post("/auth/delete", { confirm: "SUPPRIMER MON COMPTE" }), onSuccess: () => location.assign("/") });
  return <Sheet title="Supprimer mon compte" onClose={onClose}><p className="mb-4 text-brume">Votre portefeuille, vos transactions et vos réglages seront effacés, sans retour possible.</p>{m.error && <Notice kind="bad">{m.error.message}</Notice>}<div className="flex gap-3"><Button className="flex-1" onClick={onClose}>Annuler</Button><Button kind="danger" className="flex-1" busy={m.isPending} onClick={() => m.mutate()}>Supprimer</Button></div></Sheet>;
}
function Reset({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const [cash, setCash] = useState("1000");
  const m = useMutation({ mutationFn: () => post("/portfolio/reset", { confirm: "REMETTRE A ZERO", initial_cash: Number(cash.replace(",", ".")) }), onSuccess: () => { qc.invalidateQueries(); toast("Portefeuille remis à zéro"); onClose(); } });
  return <Sheet title="Remettre le portefeuille à zéro" onClose={onClose}><p className="mb-4 text-brume">Toutes les positions et la courbe du capital seront effacées, sans retour possible. Les transactions et la mémoire de l'IA sont conservées.</p>{m.error && <Notice kind="bad">{m.error.message}</Notice>}<Field label="Nouveau capital virtuel" suffix="€" inputMode="decimal" value={cash} onChange={(e) => setCash(e.target.value)} /><div className="flex gap-3"><Button className="flex-1" onClick={onClose}>Annuler</Button><Button kind="danger" className="flex-1" busy={m.isPending} onClick={() => m.mutate()}>Remettre à zéro</Button></div></Sheet>;
}
function FeesSheet({ fees, onClose }: { fees: Record<string, Fee>; onClose: () => void }) {
  const qc = useQueryClient(), toast = useToast();
  const s = (x: number) => String(Number(x.toPrecision(8))).replace(".", ","), n = (x: string) => Number(x.replace(",", "."));
  const [v, set] = useState(() => Object.fromEntries(Object.entries(fees).map(([k, f]) => [k, { rate: s(f.rate * 100), slippage: s(f.slippage * 100), minimum: s(f.minimum) }])));
  const m = useMutation({ mutationFn: () => put("/settings/fees", Object.fromEntries(Object.entries(v).map(([k, f]) => [k, { rate: Number((n(f.rate) / 100).toPrecision(8)), slippage: Number((n(f.slippage) / 100).toPrecision(8)), minimum: n(f.minimum) }]))), onSuccess: () => { qc.invalidateQueries({ queryKey: ["settings"] }); toast("Frais enregistrés"); onClose(); } });
  return <Sheet title="Frais et slippage" onClose={onClose}><p className="mb-4 text-[14px] text-brume">Appliqués à chaque ordre virtuel, aux backtests et à l'apprentissage. Reprenez ceux de votre courtier pour une simulation réaliste.</p>{Object.entries(v).map(([k, f]) => <fieldset key={k}><legend className="mb-1 font-medium">{MARKETS[k as Market]}</legend><div className="grid grid-cols-3 gap-2">{(["rate", "minimum", "slippage"] as const).map((p) => <Field key={p} label={{ rate: "Frais", minimum: "Minimum", slippage: "Slippage" }[p]} suffix={p === "minimum" ? "€" : "%"} inputMode="decimal" value={f[p]} onChange={(e) => set({ ...v, [k]: { ...f, [p]: e.target.value } })} />)}</div></fieldset>)}{m.error && <Notice kind="bad">{m.error.message}</Notice>}<Button kind="main" className="w-full" busy={m.isPending} onClick={() => m.mutate()}>Enregistrer les frais</Button></Sheet>;
}
const ACTIONS: Record<string, string> = { "compte.creation": "Création du compte", "connexion.reussie": "Connexion", "connexion.echec": "Échec de connexion", "connexion.google": "Connexion avec Google", "connexion.google_refusee": "Connexion Google refusée", "compte.google_lie": "Compte Google lié", "compte.creation_google": "Nouveau compte créé avec Google", "membre.invitation": "Invitation ajoutée", "membre.invitation_retiree": "Invitation retirée", "membre.acces": "Accès modifié", "membre.suppression": "Compte d'un membre supprimé", "compte.mot_de_passe": "Mot de passe modifié", "ia.activation": "IA activée", "ia.suspension": "IA suspendue", "ordre.buy": "Achat manuel", "ordre.sell": "Vente manuelle", "position.protection": "Stop ou objectif modifié", "portefeuille.remise_a_zero": "Portefeuille remis à zéro", "coupe_circuit.rearmement": "Coupe-circuit réarmé", "moteur.cycle_manuel": "Analyse lancée à la main", "push.abonnement": "Notifications activées sur un appareil", "strategie.retour": "Retour à une version de stratégie", "reglages.risk": "Limites de risque modifiées", "reglages.fees": "Frais modifiés", "reglages.auto": "Auto Trader réglé", "reglages.notify": "Notifications réglées" };
function Audit() {
  const q = useQuery({ queryKey: ["audit"], queryFn: () => api<{ id: number; at: string; action: string; ip: string }[]>("/audit?limit=12") });
  return <Section title="Activité du compte"><Query q={q} rows={3}>{(d) => <>{d.map((a) => <div key={a.id} className="filet flex justify-between gap-3 border-b py-2 text-[14px]"><span>{ACTIONS[a.action] ?? a.action}</span><span className="shrink-0 text-brume">{dateTime(a.at)}</span></div>)}</>}</Query></Section>;
}
