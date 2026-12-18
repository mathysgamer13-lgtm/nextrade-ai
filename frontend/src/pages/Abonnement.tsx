import { useMutation, useQuery } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { api, post } from "../lib/api";
import { date, eur } from "../lib/format";
import type { PlanStatus } from "../lib/types";
import { Collier } from "../ui/scenes";
import { Button, Notice, Page, Query, Section, cx, useToast } from "../ui/kit";

export type TierKey = "essentiel" | "pro" | "elite";
export interface Tier { name: string; price_eur: number; messages: number; backtest: boolean; capital: boolean }
export type Plans = Record<TierKey, Tier> & { trial_days: number };
export const KEYS: TierKey[] = ["essentiel", "pro", "elite"];
export const perks = (t: Tier) => ["L'IA achète et vend seule sur votre capital virtuel", "Elle apprend de ses gains et de ses pertes", `${t.messages} messages par jour pour lui parler`, ...(t.backtest ? ["Backtesting des stratégies"] : []), ...(t.capital ? ["Capital virtuel de départ au choix"] : [])];
const SOURCE: Record<string, string> = { essai: "Essai gratuit", stripe: "Abonnement payé", cadeau: "Offert" };

export default function Abonnement() {
  const q = useQuery({ queryKey: ["billing"], queryFn: () => api<{ status: PlanStatus; plans: Plans }>("/billing") });
  const [params] = useSearchParams(), toast = useToast();
  const go = (u: { url: string }) => { location.href = u.url; };
  const [waiver, setWaiver] = useState(false);
  const buy = useMutation({ mutationFn: (plan: TierKey) => post<{ url: string }>("/billing/checkout", { plan, waiver }), onSuccess: go, onError: (e: Error) => toast(e.message, true) });
  const manage = useMutation({ mutationFn: () => post<{ url: string }>("/billing/portal"), onSuccess: go, onError: (e: Error) => toast(e.message, true) });
  const lvl = (k: string) => KEYS.indexOf(k as TierKey);
  return (
    <Page title="Abonnement" scene={<Collier label="Les trois formules" beads={KEYS.map((_, i) => ({ c: ["185 236 217", "242 198 207", "205 191 242"][i], full: lvl(q.data?.status.plan ?? "") >= i || !!q.data?.status.owner, r: 9 + i * 4 }))} />}>
      <Query q={q}>{({ status: st, plans }) => <>
        {params.get("paye") && !st.active && <Notice>Paiement reçu. L'accès s'ouvre dans quelques secondes, le temps que la banque confirme.</Notice>}
        {st.owner ? <Notice>Vous êtes le propriétaire : tout est inclus, gratuitement.</Notice>
          : st.active ? <p className="mb-8 text-[17px]">Formule <span className="font-semibold">{st.name}</span>, {SOURCE[st.source]?.toLowerCase()}, jusqu'au {date(st.until)}.{st.stripe && <> Elle se renouvelle chaque mois. <button type="button" className="text-perle" disabled={manage.isPending} onClick={() => manage.mutate()}>Gérer ou résilier</button></>}</p>
          : <Notice kind="warn">Votre compte est en lecture seule : vous voyez tout, mais l'IA ne travaille plus pour vous. Choisissez une formule pour la relancer.</Notice>}
        {!st.owner && !st.payments && <Notice>Le paiement en ligne n'est pas encore ouvert. Demandez au propriétaire de vous offrir un mois.</Notice>}
        {!st.owner && st.payments && <label className="mb-4 flex max-w-prose gap-3 text-[14px] text-brume"><input type="checkbox" checked={waiver} onChange={(e) => setWaiver(e.target.checked)} className="mt-0.5 size-5 shrink-0 accent-perle" />
          <span>J'accepte les <a href="/api/legal/cgu" target="_blank" className="text-perle underline">conditions générales</a>, je demande l'accès immédiat au service et je reconnais perdre ainsi mon droit de rétractation de 14 jours.</span></label>}
        <div className="cascade grid gap-4 lg:grid-cols-3">{KEYS.map((k, i) => {
          const t = plans[k], mine = st.active && st.plan === k, top = k === "pro";
          return (
            <div key={k} className={cx("reflet flex flex-col rounded-[28px] p-6", top ? "nacre text-nuit" : "verre")}>
              <p className={cx("text-[14px] font-medium", top ? "text-nuit/70" : "text-brume")}>{top ? "La plus choisie" : i === 2 ? "Tout compris" : "Pour commencer"}</p>
              <h2 className="titre text-[34px]! font-medium">{t.name}</h2>
              <p className="mb-5"><span className="titre text-[44px] leading-none">{eur(t.price_eur)}</span><span className={top ? "text-nuit/70" : "text-brume"}> par mois</span></p>
              <ul className="mb-6 flex-1 space-y-2.5 text-[15px]">{perks(t).map((p) => <li key={p} className="flex gap-2.5"><Check size={18} className={cx("mt-0.5 shrink-0", top ? "text-nuit" : "text-perle")} />{p}</li>)}</ul>
              {st.owner ? null : mine ? <p className="flex min-h-11 items-center justify-center font-semibold">Votre formule</p>
                : <Button kind={top ? "quiet" : "main"} className={cx("w-full", top && "bg-nuit! text-papier!")} busy={buy.isPending && buy.variables === k} disabled={!st.payments || !waiver || buy.isPending} onClick={() => buy.mutate(k)}>{st.active && st.stripe ? "Changer pour " + t.name : "Choisir " + t.name}</Button>}
            </div>
          );
        })}</div>
        <Section className="mt-10" title="Bon à savoir">
          <ul className="max-w-prose list-disc space-y-2 py-3 pl-5 text-[14px] text-brume">
            <li>L'IA investit de l'argent virtuel, ou de l'argent fictif sur un compte démo de courtier. Ses analyses sont automatiques et les mêmes pour tous : ce ne sont pas des conseils en investissement, et les résultats passés ne garantissent rien.</li>
            <li>Le site ne passe jamais d'ordre avec votre argent réel. Si vous investissez pour de vrai, vous le faites vous-même chez votre courtier.</li>
            {plans.trial_days > 0 && <li>Chaque nouveau compte a {plans.trial_days} jours d'essai gratuit de la formule Pro, sans carte bancaire.</li>}
            <li>Le paiement est géré par Stripe : le site ne voit jamais votre carte. Vous pouvez résilier à tout moment ; l'accès dure jusqu'à la fin du mois payé.</li>
            <li>Sans abonnement, votre compte reste visible en lecture seule. Rien n'est effacé.</li>
          </ul>
          <p className="text-[13px]"><a className="text-perle underline" href="/api/legal/cgu" target="_blank">Conditions générales</a> · <a className="text-perle underline" href="/api/legal/mentions" target="_blank">Mentions légales</a></p>
        </Section>
      </>}</Query>
    </Page>
  );
}
