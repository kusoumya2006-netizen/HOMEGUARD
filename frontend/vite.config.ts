import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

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
