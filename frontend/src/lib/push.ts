import { api, post } from "./api";

export const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
export const isInstalled = matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true;

export function pushBlocker(): string | null {
  if (isIOS && !isInstalled) return "Sur iPhone, les notifications exigent d'abord d'ajouter l'application à l'écran d'accueil, puis de l'ouvrir depuis son icône.";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "Ce navigateur ne prend pas en charge les notifications. Sur iPhone, iOS 16.4 ou plus récent est nécessaire.";
  if (Notification.permission === "denied") return "Les notifications sont refusées pour cette application. Réactivez-les dans les réglages de l'appareil.";
  return null;
}
const bytes = (b64: string) => Uint8Array.from(atob(b64.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (b64.length % 4)) % 4)), (c) => c.charCodeAt(0));

export async function currentSubscription() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return (await reg?.pushManager.getSubscription()) ?? null;
}
export async function enablePush() {
  const permission = Notification.requestPermission(); // doit suivre immédiatement le toucher, sinon iOS l'ignore
  if ((await permission) !== "granted") throw new Error("Autorisation refusée");
  const { public_key } = await api<{ public_key: string }>("/push");
  const reg = await navigator.serviceWorker.ready;
  const sub = (await reg.pushManager.getSubscription()) ?? (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(public_key) }));
  const j = sub.toJSON();
  await post("/push/subscribe", { endpoint: j.endpoint, keys: j.keys });
}
export async function disablePush() {
  const sub = await currentSubscription();
  if (!sub) return;
  await post("/push/unsubscribe", { endpoint: sub.endpoint });
  await sub.unsubscribe();
}
