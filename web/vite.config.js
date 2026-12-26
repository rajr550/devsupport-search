import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";
export default defineConfig({
  plugins: [tailwindcss()],
  base: "/static/",
  build: {
    outDir: "../services/api/src/devsupport_api/static",
    emptyOutDir: false,
  },
});
