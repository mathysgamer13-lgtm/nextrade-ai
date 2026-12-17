import { useNavigate } from "react-router";
import { Segmented } from "./kit";

/** Passage d'un profil à l'autre. Visible du propriétaire seulement. */
export function Profils({ at }: { at: "virtuel" | "demo" | "live" }) {
  const nav = useNavigate();
  return <Segmented label="Profil" value={at} onChange={(v) => nav(v === "virtuel" ? "/" : `/courtier/${v}`)} options={[["virtuel", "Virtuel"], ["demo", "Démo courtier"], ["live", "Argent réel"]]} />;
}
