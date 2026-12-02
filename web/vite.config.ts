import { defineConfig } from "vite";

// In dev, Vite serves the UI on :5173 and forwards API, file and WebSocket traffic to FastAPI.
export default defineConfig({
  server: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", ws: true },
      "/files": "http://127.0.0.1:8000",
    },
  },
});
