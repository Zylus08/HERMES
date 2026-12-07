import { defineConfig } from "vite";

export default defineConfig({
  build: {
    outDir: "../hermes/nexus_ui",
    emptyOutDir: true,
    rollupOptions: { output: { entryFileNames: "assets/nexus.js", assetFileNames: "assets/nexus.[ext]" } },
  },
});
