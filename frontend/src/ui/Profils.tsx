import { useNavigate } from "react-router";
import { useOwner } from "../app";
import { Segmented } from "./kit";

/** Passage d'un profil à l'autre. L'argent réel n'apparaît que pour le propriétaire. */
export function Profils({ at }: { at: "virtuel" | "demo" | "live" }) {
  const nav = useNavigate(), owner = useOwner();
  return <Segmented label="Profil" value={at} onChange={(v) => nav(v === "virtuel" ? "/" : `/courtier/${v}`)} options={[["virtuel", "Virtuel"], ["demo", "Démo courtier"], ...(owner ? [["live", "Argent réel"] as [string, string]] : [])]} />;
}
