import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { mockApi } from "./mock/mockApi";

// `npm run dev:mock`: the MPOS frontend with a fake /api (mock/mockApi.ts) instead of
// the FastAPI backend on :8028, so every screen opens without the databases.
export default defineConfig({
  plugins: [react(), mockApi()],
  server: { port: 5174, strictPort: true },
});
