import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: `npm run dev` on :5173 proxies to the one-portal server (python -m uvicorn app.main:app --port 8010).
// Prod: `npm run build` writes dist/, which FastAPI serves at /.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The one-portal server (app.main, :8010) has the MPOS /api and the E-com tab's /portal/api
    proxy: { "/api": "http://localhost:8010", "/portal": "http://localhost:8010" },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
