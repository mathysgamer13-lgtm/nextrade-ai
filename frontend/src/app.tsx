import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, Bell, BookOpen, Bot, BrainCircuit, CandlestickChart, FlaskConical, Globe, GraduationCap, History, Crown, House, Landmark, LayoutDashboard, Menu, MessageCircle, Search, ServerCog, Settings, ShieldCheck, Shapes, UsersRound, Wallet } from "lucide-react";
import { Component, Suspense, createContext, lazy, useContext, useEffect, useLayoutEffect, useRef, useState, type ComponentType, type ReactNode } from "react";
import { BrowserRouter, Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router";
import { ApiError, api } from "./lib/api";
import { ago, eur, pct, setHidden } from "./lib/format";
import { startLive, stopLive, useOnAct } from "./lib/live";
import type { Act, AuthState, Engine, PlanStatus, Preferences } from "./lib/types";
import { Button, Notice, Skeleton, Titre, Toasts, cx, tone } from "./ui/kit";
import { Parleur } from "./ui/Parler";
import { Perle } from "./ui/Perle";
import { setMotion } from "./ui/motion";

const page = (f: () => Promise<{ default: ComponentType }>) => lazy(f);
const Dashboard = page(() => import("./pages/Dashboard")), Markets = page(() => import("./pages/Markets")), SearchPage = page(() => import("./pages/Search")), AssetPage = page(() => import("./pages/Asset")),
  Charts = page(() => import("./pages/Charts")), PortfolioPage = page(() => import("./pages/Portfolio")), OrderPage = page(() => import("./pages/Order")), Auto = page(() => import("./pages/Auto")),
  Brain = page(() => import("./pages/Brain")), Journal = page(() => import("./pages/Journal")), Strategies = page(() => import("./pages/Strategies")), BacktestPage = page(() => import("./pages/Backtest")),
  Risk = page(() => import("./pages/Risk")), HistoryPage = page(() => import("./pages/History")), SettingsPage = page(() => import("./pages/Settings")), Server = page(() => import("./pages/Server")),
  Direct = page(() => import("./pages/Direct")), Lecons = page(() => import("./pages/Lecons")), Comptes = page(() => import("./pages/Comptes")), Parler = page(() => import("./pages/Parler")), Abonnement = page(() => import("./pages/Abonnement")), Admin = page(() => import("./pages/Admin")), Courtier = page(() => import("./pages/Courtier")),
  Notifications = page(() => import("./pages/Notifications")), Auth = lazy(() => import("./pages/Auth"));

export const SCREENS: [string, string, ComponentType<{ size?: number }>, string][] = [
  ["/", "Accueil", House, "Capital, positions et meilleures opportunités"], ["/marches", "Marchés", Globe, "Tous les actifs suivis, par marché"], ["/recherche", "Recherche", Search, "Trouver une action, un ETF, une crypto"],
  ["/graphiques", "Graphiques", CandlestickChart, "Cours, moyennes, volumes et RSI"], ["/portefeuille", "Portefeuille", Wallet, "Positions, stops et objectifs"], ["/ordre", "Acheter / Vendre", ArrowLeftRight, "Passer un ordre virtuel"],
  ["/parler", "Parler à l'IA", MessageCircle, "Lui dire ce que vous voulez, lui demander ses raisons"], ["/direct", "En direct", Activity, "Tout ce que fait l'IA, au moment où elle le fait"], ["/lecons", "Ce que l'IA apprend", GraduationCap, "Leçons de ses gains et de ses pertes"], ["/auto", "Auto Trader", Bot, "Activer, régler ou suspendre l'IA"], ["/brain", "NEXTRADE BRAIN", BrainCircuit, "Prédictions, modèles et régimes"], ["/journal", "Journal d'apprentissage", BookOpen, "Séances, réglages, incidents et décisions"],
  ["/strategies", "Stratégies", Shapes, "Résultats et versions des cinq stratégies"], ["/backtest", "Backtesting", FlaskConical, "Tester une stratégie sur le passé"], ["/risques", "Gestion des risques", ShieldCheck, "Limites, corrélations, coupe-circuit"],
  ["/historique", "Historique", History, "Toutes les transactions"], ["/parametres", "Paramètres", Settings, "Compte, frais, notifications"], ["/serveur", "Statut du serveur", ServerCog, "Moteur, fournisseurs, sauvegardes"],
  ["/courtier", "Courtier et argent réel", Landmark, "Compte démo, puis vrai argent, sous conditions"], ["/abonnement", "Abonnement", Crown, "Votre formule, et les autres"], ["/admin", "Administration", LayoutDashboard, "Abonnés, mois offerts, formules et prix"], ["/comptes", "Comptes", UsersRound, "Inviter d'autres personnes"],
];
/** Écrans réservés au propriétaire. */
const OWNER = ["/comptes", "/courtier", "/admin"];
const TABS = ["/", "/marches", "/direct", "/portefeuille"];

const DEFAULTS: Preferences = { start_page: "/", chart_type: "candles", chart_interval: "1d", show_averages: true, hide_amounts: false, motion: true };
const PrefsCtx = createContext<Preferences>(DEFAULTS);
export const usePrefs = () => useContext(PrefsCtx);
const OwnerCtx = createContext(false);
export const useOwner = () => useContext(OwnerCtx);
export const useScreens = () => { const o = useContext(OwnerCtx); return SCREENS.filter((s) => o || !OWNER.includes(s[0])); };
export const useEngine = () => useQuery({ queryKey: ["engine"], queryFn: () => api<Engine>("/engine"), refetchInterval: 20_000 });

const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 10_000, refetchOnWindowFocus: true, retry: (n, e) => e instanceof ApiError && e.waking ? n < 6 : n < 1 && !(e instanceof ApiError && e.status < 500), retryDelay: (n) => Math.min(12_000, 1500 * 2 ** n) } },
});

/** Bandeau permanent : dit en une ligne si le moteur travaille vraiment. */
function EngineRail() {
  const { data: e, error } = useEngine();
  const unread = useQuery({ queryKey: ["notifications"], queryFn: () => api<{ unread: number }>("/notifications?limit=50"), refetchInterval: 60_000 }).data?.unread;
  const bad = error || e?.state === "stopped" || e?.halted, warn = e?.data_suspended || e?.state === "never";
  const text = error ? (error as Error).message : !e ? "Connexion au serveur" : e.halted ? "Coupe-circuit déclenché" : e.state === "stopped" ? `Moteur arrêté, dernier cycle ${ago(e.last_cycle_at)}` : e.state === "never" ? "Premier cycle en attente"
    : e.data_suspended ? "Achats suspendus, données insuffisantes" : e.state === "running" ? "Analyse des marchés en cours" : e.analysed_hour ? `${e.analysed_hour} analyses en une heure, dernière ${ago(e.last_cycle_at)}` : `Dernier cycle ${ago(e.last_cycle_at)}`;
  return (
    <div className="sticky top-0 z-30 bg-nuit/70 pt-[env(safe-area-inset-top)] backdrop-blur-xl">
      <div className="mx-auto flex h-11 max-w-6xl items-center gap-2.5 px-4 text-[13px] lg:px-8">
        <Link to={e?.halted ? "/risques" : "/serveur"} className="flex min-h-11 min-w-0 flex-1 items-center gap-2.5">
          <span aria-hidden className={cx("size-2 shrink-0 rounded-full", bad ? "bg-corail" : warn ? "bg-ambre" : e ? "bg-emeraude" : "bg-ligne", e?.state === "running" && "animate-pulse")} />
          <span className="truncate text-brume">{text}</span>
        </Link>
        {e && <Link to="/auto" className={cx("flex min-h-11 items-center px-1 font-medium", e.ai_enabled && !e.halted ? "text-emeraude" : "text-brume")}>{e.ai_enabled ? "IA active" : "IA suspendue"}</Link>}
        <Link to="/notifications" aria-label={unread ? `${unread} notifications non lues` : "Notifications"} className="relative -mr-2 grid size-11 place-items-center text-brume"><Bell key={`c${unread ?? 0}`} size={19} className={unread ? "sonne" : undefined} />
          {!!unread && <span key={unread} className="bulle chiffre absolute right-0.5 top-1 min-w-4.5 rounded-full nacre px-1 text-center text-[11px] font-semibold leading-4.5 text-nuit">{unread > 99 ? "99" : unread}</span>}</Link>
      </div>
      <CycleLine e={e} />
    </div>
  );
}
/** Trait sous le bandeau : se remplit jusqu'au prochain passage du moteur, balaye l'écran pendant l'analyse. */
function CycleLine({ e }: { e?: Engine }) {
  const el = useRef<HTMLDivElement>(null), run = e?.state === "running";
  useEffect(() => {
    if (!e?.last_cycle_at || run || !el.current) return;
    const total = e.interval_seconds * 1000, done = Math.min(total, Math.max(0, Date.now() - +new Date(e.last_cycle_at)));
    const a = el.current.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: total, fill: "both" });
    a.currentTime = done;
    return () => a.cancel();
  }, [e?.last_cycle_at, run]);
  return <div aria-hidden className={cx("h-px bg-ligne/60", run && "balayage")}>{!run && e?.state === "ok" && <div ref={el} className="nacre h-px origin-left" />}</div>;
}
/** Annonce en haut de l'écran : un ordre vient d'être exécuté. Ferme aussitôt les données périmées. */
function Announce() {
  const qc = useQueryClient(), nav = useNavigate();
  const [a, set] = useState<Act | null>(null);
  useOnAct((x, replay) => {
    if (replay) return;
    if (x.kind === "cycle" || x.kind === "cycle_end") { qc.invalidateQueries({ queryKey: ["engine"] }); if (x.kind === "cycle_end") ["portfolio", "equity", "opportunities", "notifications"].forEach((k) => qc.invalidateQueries({ queryKey: [k] })); }
    if (x.kind === "buy" || x.kind === "sell") { ["portfolio", "trades", "decisions", "notifications"].forEach((k) => qc.invalidateQueries({ queryKey: [k] })); if (x.data.origin !== "manual") set(x); }
    if (x.kind === "lesson") qc.invalidateQueries({ queryKey: ["lessons"] });
  });
  useEffect(() => { if (!a) return; const t = setTimeout(() => set(null), 6000); return () => clearTimeout(t); }, [a]);
  if (!a) return null;
  const buy = a.kind === "buy";
  return (
    <div role="status" className="pointer-events-none fixed inset-x-0 top-[calc(env(safe-area-inset-top)+3.4rem)] z-40 flex justify-center px-3">
      <button key={a.k} type="button" onClick={() => { set(null); nav("/direct"); }} className="annonce pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-2xl verre bg-encre/90! p-3 text-left shadow-2xl shadow-black/70 backdrop-blur-xl">
        <span className={cx("grid size-10 shrink-0 place-items-center rounded-full", buy ? "nacre text-nuit" : "bg-papier text-nuit")}>{buy ? <ArrowDownLeft size={20} /> : <ArrowUpRight size={20} />}</span>
        <span className="min-w-0 flex-1"><span className="block truncate font-medium">{a.title}</span><span className="block truncate text-[13px] text-brume">{a.detail}</span></span>
        <span className="chiffre shrink-0 text-right">{buy ? eur(a.data.amount) : <span className={tone(a.data.pnl)}>{eur(a.data.pnl, true)}<span className="block text-[13px]">{pct(a.data.pct)}</span></span>}</span>
      </button>
    </div>
  );
}
function Nav() {
  const screens = useScreens();
  const { pathname } = useLocation();
  const inMenu = !TABS.includes(pathname);
  const at = inMenu ? 4 : TABS.indexOf(pathname);
  const tab = "relative flex min-h-13 flex-1 flex-col items-center justify-center gap-0.5 rounded-full text-[10.5px] font-medium transition-colors duration-300 [&_svg]:transition-transform [&_svg]:duration-300 [&_svg]:ease-rebond active:[&_svg]:scale-80";
  return (
    <>
      <nav aria-label="Navigation principale" className="fixed inset-x-3 bottom-[calc(.6rem+env(safe-area-inset-bottom)*.7)] z-30 flex rounded-full bg-encre/94 p-1.5 shadow-[0_18px_50px_rgb(0_0_0/.75),inset_0_0_0_1px_rgb(255_250_244/.1)] backdrop-blur-2xl lg:hidden">
        <span aria-hidden className="absolute inset-y-1.5 left-1.5 w-[calc((100%-.75rem)/5)] transition-transform duration-600 ease-vif" style={{ transform: `translateX(${at * 100}%)` }}><span className="nacre moire block size-full rounded-full" /></span>
        {SCREENS.filter((s) => TABS.includes(s[0])).sort((a, b) => TABS.indexOf(a[0]) - TABS.indexOf(b[0])).map(([to, label, Icon]) => <NavLink key={to} to={to} end className={({ isActive }) => cx(tab, isActive ? "text-nuit" : "text-brume")}><Icon size={22} />{label}</NavLink>)}
        <NavLink to="/menu" className={cx(tab, inMenu ? "text-nuit" : "text-brume")}><Menu size={22} />Menu</NavLink>
      </nav>
      <nav aria-label="Navigation principale" className="sticky top-0 hidden h-dvh w-60 shrink-0 overflow-y-auto border-r border-ligne px-3 py-5 lg:block">
        <div className="mb-5 flex items-center gap-2.5 px-3 font-semibold"><img src="/icons/icon-192.png" alt="" className="size-7 rounded-md" />NEXTRADE AI</div>
        {screens.map(([to, label, Icon]) => <NavLink key={to} to={to} end className={({ isActive }) => cx("flex min-h-10 items-center gap-3 rounded-full px-3.5 text-[14px] transition-colors", isActive ? "nacre font-semibold text-nuit" : "text-brume hover:text-papier")}><Icon size={18} />{label}</NavLink>)}
      </nav>
    </>
  );
}
function MenuPage() {
  const screens = useScreens();
  useEffect(() => { document.title = "Menu · NEXTRADE AI"; }, []);
  const list = screens.filter((s) => !TABS.includes(s[0]));
  return <div className="px-5 pb-10 pt-5"><Titre className="mb-6">Menu</Titre><div className="grid grid-cols-2 gap-3">{list.map(([to, label, Icon, d], i) => (
    <Link key={to} to={to} style={{ "--i": i } as React.CSSProperties} className={cx("tuile verre reflet flex min-h-36 flex-col justify-between rounded-[26px] p-4.5 transition-transform duration-300 active:scale-95", i === 0 && "col-span-2 min-h-28!")}>
      <span className="text-perle"><Icon size={25} /></span><span><span className="block font-semibold leading-tight">{label}</span><span className="mt-1 block text-[13px] leading-snug text-brume">{d}</span></span></Link>))}</div></div>;
}

class Boundary extends Component<{ children: ReactNode }, { e: Error | null }> {
  state = { e: null as Error | null };
  static getDerivedStateFromError(e: Error) { return { e }; }
  componentDidCatch(e: Error) {
    // Fichier d'une ancienne version disparu après un déploiement : un seul rechargement automatique.
    if (/dynamically imported|Importing a module|preload/i.test(e.message)) try { if (!sessionStorage.getItem("nt-reload")) { sessionStorage.setItem("nt-reload", "1"); location.reload(); } } catch { /* stockage indisponible */ }
  }
  render() { return this.state.e ? <div className="p-4"><Notice kind="bad">Cet écran a rencontré une erreur : {this.state.e.message}</Notice><Button onClick={() => location.reload()}>Recharger l'application</Button></div> : this.props.children; }
}

function UpdateBar() {
  const [w, set] = useState<ServiceWorker | null>(null);
  useEffect(() => {
    if (!("serviceWorker" in navigator) || import.meta.env.DEV) return;
    const had = !!navigator.serviceWorker.controller;
    navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then((r) => {
      if (r.waiting && had) set(r.waiting);
      r.addEventListener("updatefound", () => { const n = r.installing; n?.addEventListener("statechange", () => { if (n.state === "installed" && had) set(n); }); });
      const check = () => { if (!document.hidden) r.update().catch(() => {}); };
      document.addEventListener("visibilitychange", check);
    }).catch(() => {});
    if (had) navigator.serviceWorker.addEventListener("controllerchange", () => location.reload());
  }, []);
  return w && <div className="mx-auto max-w-6xl px-4 pt-3 lg:px-8"><Notice action={<button type="button" className="text-perle" onClick={() => w.postMessage("update")}>Mettre à jour</button>}>Une nouvelle version est prête.</Notice></div>;
}

/** Essai ou lecture seule : une ligne discrète, toujours au même endroit. */
function PlanBar({ plan }: { plan: PlanStatus | null }) {
  const { pathname } = useLocation();
  if (!plan || plan.owner || pathname === "/abonnement") return null;
  const left = plan.until ? Math.ceil((+new Date(plan.until) - Date.now()) / 86_400_000) : 0;
  if (plan.active && !(plan.source === "essai" || (plan.source === "cadeau" && left <= 5))) return null;
  return <Link to="/abonnement" className={cx("relative z-10 flex min-h-10 items-center justify-center gap-2 px-4 text-center text-[14px] font-medium", plan.active ? "nacre text-nuit" : "bg-ambre text-nuit")}>
    {plan.active ? `${plan.source === "essai" ? "Essai gratuit" : "Mois offerts"} : encore ${left} jour${left > 1 ? "s" : ""}. Voir les formules` : "Lecture seule : l'IA ne travaille plus pour vous. Choisir une formule"}</Link>;
}
function Shell({ prefs, plan }: { prefs: Preferences; plan: PlanStatus | null }) {
  const nav = useNavigate(), loc = useLocation();
  useEffect(() => {
    startLive();
    const go = (e: MessageEvent) => { if (e.data?.type === "navigate") nav(e.data.url); };
    navigator.serviceWorker?.addEventListener("message", go);
    if (loc.pathname === "/" && prefs.start_page !== "/") nav(prefs.start_page, { replace: true });
    return () => { navigator.serviceWorker?.removeEventListener("message", go); stopLive(); };
  }, []);
  // Le nouvel écran s'ouvre en iris depuis l'endroit touché.
  useEffect(() => {
    const at = (e: PointerEvent) => { const s = document.documentElement.style; s.setProperty("--px", `${e.clientX - (innerWidth >= 960 ? 240 : 0)}px`); s.setProperty("--py", `${Math.max(0, e.clientY - 46)}px`); };
    addEventListener("pointerdown", at, true);
    return () => removeEventListener("pointerdown", at, true);
  }, []);
  useLayoutEffect(() => { window.scrollTo(0, 0); }, [loc.pathname]);
  return (
    <div className="lg:flex">
      <Nav />
      <div className="min-w-0 flex-1 relative pb-[calc(6.5rem+env(safe-area-inset-bottom))] lg:pb-0">
        <div aria-hidden className="halo" /><EngineRail /><PlanBar plan={plan} /><Announce /><UpdateBar />
        <main key={loc.pathname} className="iris relative"><Boundary><Suspense fallback={<div className="mx-auto max-w-6xl p-4 pt-8 lg:px-8"><Skeleton /></div>}><Routes>
          <Route path="/" element={<Dashboard />} /><Route path="/marches" element={<Markets />} /><Route path="/recherche" element={<SearchPage />} /><Route path="/actif/:symbol" element={<AssetPage />} />
          <Route path="/graphiques" element={<Charts />} /><Route path="/portefeuille" element={<PortfolioPage />} /><Route path="/ordre" element={<OrderPage />} /><Route path="/auto" element={<Auto />} /><Route path="/direct" element={<Direct />} /><Route path="/lecons" element={<Lecons />} /><Route path="/comptes" element={<Comptes />} /><Route path="/abonnement" element={<Abonnement />} /><Route path="/admin" element={<Admin />} /><Route path="/parler" element={<Parler />} /><Route path="/courtier" element={<Courtier />} /><Route path="/courtier/:mode" element={<Courtier />} /><Route path="/brain" element={<Brain />} />
          <Route path="/journal" element={<Journal />} /><Route path="/strategies" element={<Strategies />} /><Route path="/backtest" element={<BacktestPage />} /><Route path="/risques" element={<Risk />} /><Route path="/historique" element={<HistoryPage />} />
          <Route path="/parametres" element={<SettingsPage />} /><Route path="/serveur" element={<Server />} /><Route path="/notifications" element={<Notifications />} /><Route path="/menu" element={<MenuPage />} />
          <Route path="*" element={<div className="p-4"><h1 className="mb-3">Page introuvable</h1><Link to="/" className="text-perle">Revenir à l'accueil</Link></div>} />
        </Routes></Suspense></Boundary></main>
      </div>
      <Parleur />
    </div>
  );
}

function Gate() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["auth"], queryFn: () => api<AuthState>("/auth/state"), staleTime: Infinity, refetchOnWindowFocus: false });
  const [slow, setSlow] = useState(false);
  useEffect(() => { const t = setTimeout(() => setSlow(true), 3000); return () => clearTimeout(t); }, []);
  useEffect(() => { const out = () => { qc.clear(); qc.invalidateQueries({ queryKey: ["auth"] }); }; window.addEventListener("nt:deconnecte", out); return () => window.removeEventListener("nt:deconnecte", out); }, [qc]);
  if (!q.data) return (
    <div className="grid min-h-dvh place-content-center gap-4 px-8 text-center"><Perle size={190} energy={0.5} className="mx-auto" />
      {q.error ? <><p className="max-w-xs text-brume">{(q.error as Error).message}</p><Button onClick={() => q.refetch()} busy={q.isFetching}>Réessayer</Button></>
        : slow && <p className="max-w-xs text-brume"><Activity size={16} className="mr-2 inline animate-pulse text-perle" />Le serveur gratuit se réveille. Cela peut prendre une minute.</p>}</div>
  );
  if (!q.data.authenticated) return <Suspense fallback={null}><Auth setup={q.data.needs_setup} google={q.data.google_enabled} /></Suspense>;
  const prefs = { ...DEFAULTS, ...q.data.preferences };
  setHidden(prefs.hide_amounts);
  setMotion(prefs.motion);
  return <PrefsCtx.Provider value={prefs}><OwnerCtx.Provider value={q.data.role === "owner"}><Shell prefs={prefs} plan={q.data.plan} key={String(prefs.hide_amounts)} /></OwnerCtx.Provider></PrefsCtx.Provider>;
}
export const App = () => <QueryClientProvider client={client}><Toasts><BrowserRouter><Gate /></BrowserRouter></Toasts></QueryClientProvider>;
