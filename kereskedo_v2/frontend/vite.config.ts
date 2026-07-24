import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// A /api és /ws kéréseket a backendre proxyzzuk (uvicorn: 8000),
// így a fejlesztés alatt nincs CORS-gond, és a kód relatív URL-t használhat.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});
