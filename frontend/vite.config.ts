import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the Vite server proxies API and WebSocket paths to the API
// container (http://127.0.0.1:8080). In production FastAPI serves the built
// files itself, so the browser only ever talks to one local origin.
const API = process.env.BOATWATCH_API ?? "http://127.0.0.1:8080";
const apiPaths = ["/auth", "/sensors", "/alerts", "/simulator", "/audit", "/health"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      ...Object.fromEntries(apiPaths.map((p) => [p, { target: API, changeOrigin: true }])),
      "/live": { target: API.replace("http", "ws"), ws: true },
    },
  },
  build: { sourcemap: false, chunkSizeWarningLimit: 900 },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test-setup.ts"],
  },
});
