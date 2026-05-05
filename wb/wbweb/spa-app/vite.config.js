import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { fileURLToPath, URL } from "node:url";

export default defineConfig({
  plugins: [vue()],
  base: "/app/",
  root: fileURLToPath(new URL(".", import.meta.url)),
  build: {
    outDir: "../app",
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      input: fileURLToPath(new URL("index.html", import.meta.url)),
      output: {
        manualChunks: {
          echarts: ["echarts/core", "echarts/charts", "echarts/components", "echarts/renderers"],
          vue: ["vue", "vue-router", "pinia"],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "^/(js|css|vendor|api|images)/.*": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
});
