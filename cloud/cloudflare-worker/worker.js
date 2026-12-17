/**
 * Réveil de NEXTRADE AI : visite l'application toutes les 5 minutes.
 * Render endort un service gratuit après 15 minutes sans visite. Éveillé, le serveur fait tourner son moteur tout seul :
 * une simple visite suffit, sans aucun secret à confier à Cloudflare.
 */
const APP = "https://nextrade-ai.onrender.com";

export default {
  async scheduled() {
    const r = await fetch(APP + "/api/live");
    console.log(r.status);
  },
  async fetch() {
    return new Response("NEXTRADE AI", { status: 404 });
  },
};
