import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built files are served by the local service (same origin) or loaded by the desktop shell.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: { outDir: "dist", sourcemap: false, target: "es2022", chunkSizeWarningLimit: 900 },
  server: { port: 5173, strictPort: true },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
