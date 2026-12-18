import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { post } from "../lib/api";
import { Perle } from "../ui/Perle";
import { Button, Field, Notice, Titre } from "../ui/kit";

/** Motifs renvoyés par le serveur après un passage par Google. */
const WHY: Record<string, string> = {
  invitation: "Cette adresse Google n'est pas invitée. Demandez au propriétaire du site de l'autoriser, puis réessayez.", complet: "Le nombre maximal de membres est atteint.", annulee: "Connexion avec Google annulée.",
  expiree: "La tentative a expiré. Recommencez.", email: "Google n'a pas confirmé cette adresse e-mail.", liaison: "Un compte existe déjà avec cette adresse. Connectez-vous par mot de passe, puis liez Google dans les paramètres.",
  configuration: "La connexion Google est mal configurée sur le serveur. Prévenez le propriétaire.", indisponible: "Google ne répond pas. Réessayez dans un instant.", jeton: "La réponse de Google n'a pas pu être vérifiée. Recommencez.", installation: "Le propriétaire doit d'abord créer son compte.",
};
export const googleMessage = () => { const c = new URLSearchParams(location.search).get("connexion"); return c && (WHY[c] ?? null); };

export default function Auth({ setup, google }: { setup: boolean; google: boolean }) {
  const qc = useQueryClient();
  const [f, set] = useState({ email: "", password: "", setup_token: "" });
  const [err, setErr] = useState(() => googleMessage() ?? ""), [busy, setBusy] = useState(false), [pass, setPass] = useState(!google);
  const bind = (k: keyof typeof f) => ({ value: f[k], onChange: (e: { target: { value: string } }) => set({ ...f, [k]: e.target.value }) });
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { await post(setup ? "/auth/setup" : "/auth/login", setup ? f : { email: f.email, password: f.password }); history.replaceState(null, "", location.pathname); await qc.invalidateQueries({ queryKey: ["auth"] }); }
    catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  return (
    <div className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-6 py-10">
      <Perle size={250} energy={busy ? 1 : 0.35} className="mx-auto mb-4" />
      <Titre className="mb-3">{setup ? "Créer votre accès" : "NEXTRADE"}</Titre>
      <p className="mb-6 text-brume">{setup ? "Cette instance n'appartient encore à personne. Le code d'installation est la valeur SETUP_TOKEN de votre serveur." : "Une IA gère un portefeuille virtuel sous vos yeux. Vous lui parlez, elle vous explique."}</p>
      {err && <Notice kind="bad">{err}</Notice>}
      {google && !setup && <a href="/api/auth/google/start" onClick={() => setBusy(true)} className="mb-3 inline-flex min-h-13 items-center justify-center rounded-full bg-papier px-4 font-semibold text-nuit transition-transform active:scale-[.97]">{busy && !pass ? "Ouverture de Google" : "Continuer avec Google"}</a>}
      {pass ? <form onSubmit={submit} className={google && !setup ? "souffle mt-4" : undefined}>
        {setup && <Field label="Code d'installation" required autoComplete="off" autoCapitalize="none" {...bind("setup_token")} />}
        <Field label="Adresse e-mail" type="email" required autoComplete="username" {...bind("email")} />
        <Field label="Mot de passe" type="password" required minLength={setup ? 12 : 1} autoComplete={setup ? "new-password" : "current-password"} hint={setup && "12 caractères minimum"} {...bind("password")} />
        <Button type="submit" kind="main" busy={busy} className="mt-2 w-full">{setup ? "Créer mon accès" : "Se connecter"}</Button>
      </form> : <Button kind="outline" onClick={() => setPass(true)}>Utiliser un mot de passe</Button>}
      <p className="mt-6 flex justify-center gap-4 text-[13px] text-brume"><a href="/confidentialite.html" className="underline">Confidentialité</a><a href="/api/legal/cgu" className="underline">Conditions</a><a href="/api/legal/mentions" className="underline">Mentions légales</a></p>
    </div>
  );
}
