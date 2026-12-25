import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Prevent Browserslist from traversing parent directories outside the frontend package.
process.env.BROWSERSLIST_ROOT_PATH ??= path.resolve(import.meta.dirname);

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/dev": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/api": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/healthz": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/readyz": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    proxy: {
      "/dev": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/api": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/healthz": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
      "/readyz": {
        target: "http://127.0.0.1:8443",
        changeOrigin: false,
      },
    },
  },
});
