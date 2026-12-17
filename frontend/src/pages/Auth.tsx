import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { post } from "../lib/api";
import { Button, Field, Notice } from "../ui/kit";

export default function Auth({ setup }: { setup: boolean }) {
  const qc = useQueryClient();
  const [f, set] = useState({ email: "", password: "", setup_token: "" });
  const [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const bind = (k: keyof typeof f) => ({ value: f[k], onChange: (e: { target: { value: string } }) => set({ ...f, [k]: e.target.value }) });
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { await post(setup ? "/auth/setup" : "/auth/login", setup ? f : { email: f.email, password: f.password }); await qc.invalidateQueries({ queryKey: ["auth"] }); }
    catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  return (
    <div className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-6 py-10">
      <img src="/icons/icon-192.png" alt="" className="mb-6 size-16 rounded-2xl" />
      <h1 className="mb-2">{setup ? "Créer votre accès" : "Connexion"}</h1>
      <p className="mb-6 text-brume">{setup ? "Cette instance n'appartient encore à personne. Le code d'installation est la valeur SETUP_TOKEN de votre serveur." : "Portefeuille virtuel : aucun ordre réel n'est jamais envoyé."}</p>
      {err && <Notice kind="bad">{err}</Notice>}
      <form onSubmit={submit}>
        {setup && <Field label="Code d'installation" required autoComplete="off" autoCapitalize="none" {...bind("setup_token")} />}
        <Field label="Adresse e-mail" type="email" required autoComplete="username" {...bind("email")} />
        <Field label="Mot de passe" type="password" required minLength={setup ? 12 : 1} autoComplete={setup ? "new-password" : "current-password"} hint={setup && "12 caractères minimum"} {...bind("password")} />
        <Button type="submit" kind="main" busy={busy} className="mt-2 w-full">{setup ? "Créer mon accès" : "Se connecter"}</Button>
      </form>
    </div>
  );
}
