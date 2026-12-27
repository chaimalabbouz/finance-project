import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => ({
  // La démonstration tient dans un seul fichier HTML, qui s'ouvre sans serveur.
  plugins: [react(), ...(mode === "demo" ? [viteSingleFile()] : [])],
  build: { outDir: mode === "demo" ? "dist-demo" : "dist" },
  server: {
    open: true,
    // 127.0.0.1 et non localhost : sous Windows, localhost peut désigner une autre adresse.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        // Si l'API s'arrête pendant une réponse, Vite garde la page en attente. On coupe, pour que la page le sache tout de suite.
        configure: (proxy) => {
          proxy.on("proxyRes", (answer, _request, page) => {
            answer.once("close", () => {
              if (!answer.complete) page.destroy();
            });
          });
        },
      },
    },
  },
  test: { environment: "jsdom", include: ["tests/**/*.test.{ts,tsx}"], testTimeout: 15_000 },
}));
