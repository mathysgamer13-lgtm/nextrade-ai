import { useEffect } from "react";
import { Discussion } from "../ui/Parler";

export default function Parler() {
  useEffect(() => { document.title = "Parler à l'IA · NEXTRADE AI"; }, []);
  return <div className="mx-auto flex h-[calc(100dvh-9.6rem-env(safe-area-inset-top)-env(safe-area-inset-bottom)*.7)] max-w-3xl flex-col px-5 pt-3 lg:h-[calc(100dvh-5rem)]"><h1 className="sr-only">Parler à l'IA</h1><Discussion className="h-full" /></div>;
}
