import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import tailwind from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

/** Inscrit dans le service worker la liste exacte des fichiers produits et une version qui en dépend. */
function serviceWorker(): Plugin {
  return {
    name: "nextrade-sw",
    apply: "build",
    closeBundle() {
      const files = readdirSync("dist/assets").filter((f) => !f.endsWith(".woff")).map((f) => "/assets/" + f).sort();
      const list = ["/", "/manifest.webmanifest", "/icons/icon-192.png", ...files];
      const html = readFileSync("dist/index.html", "utf8");
      const version = createHash("sha256").update(html + list.join()).digest("hex").slice(0, 12);
      const sw = readFileSync("dist/sw.js", "utf8").replace('"__VERSION__"', JSON.stringify(version)).replace('["__PRECACHE__"]', JSON.stringify(list));
      writeFileSync("dist/sw.js", sw);
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwind(), serviceWorker()],
  build: { target: "es2022", chunkSizeWarningLimit: 600 },
  server: { proxy: { "/api": { target: "http://localhost:8000", ws: true } } },
});
