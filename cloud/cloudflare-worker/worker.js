/**
 * Réveil de NEXTRADE AI : toutes les 5 minutes, demande un cycle au serveur.
 * Render endort un service gratuit après 15 minutes sans visite ; cet appel l'en empêche et relance le moteur s'il s'est arrêté.
 *
 * Variables à définir dans Cloudflare : APP_URL (https://votre-app.onrender.com) et ENGINE_TOKEN (de type « Secret »).
 * Déclencheur : Cron Trigger « * / 5 * * * * » (sans les espaces autour de la barre).
 */
export async function wake(env, fetcher = fetch) {
  const url = new URL("/api/engine/tick", env.APP_URL);
  if (url.protocol !== "https:") throw new Error("APP_URL doit commencer par https://");
  let last = "aucune réponse";
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      // Un réveil à froid prend jusqu'à une minute.
      const r = await fetcher(url, { method: "POST", headers: { Authorization: `Bearer ${env.ENGINE_TOKEN}` }, signal: AbortSignal.timeout(90_000) });
      if (r.status === 202) return { ok: true, attempt, ...(await r.json()) };
      last = `réponse ${r.status}`;
      if (r.status === 401) break; // mauvais jeton : insister ne servirait à rien
    } catch (e) {
      last = String(e?.name ?? e);
    }
  }
  return { ok: false, error: last };
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(wake(env).then((r) => console.log(JSON.stringify(r))));
  },
  // Aucune page publique : l'adresse du Worker ne permet pas de déclencher le moteur.
  async fetch() {
    return new Response("NEXTRADE AI", { status: 404 });
  },
};
