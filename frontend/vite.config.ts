import fs from "node:fs";
import path from "node:path";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

/** Preloads the single self-hosted Inter Variable latin woff2 asset in production HTML. */
function preloadInterFont(): Plugin {
  return {
    name: "preload-inter-font",
    transformIndexHtml: {
      order: "post",
      handler(html, ctx) {
        if (!ctx.bundle) {
          return html;
        }
        const fontFile = Object.keys(ctx.bundle).find(
          (file) =>
            file.includes("inter-latin-wght-normal") && file.endsWith(".woff2")
        );
        if (!fontFile) {
          return html;
        }
        const preloadTag = `    <link rel="preload" as="font" type="font/woff2" crossorigin href="/${fontFile}" />\n`;
        return html.replace("</head>", `${preloadTag}  </head>`);
      },
    },
  };
}

export default defineConfig({
  plugins: [react(), preloadInterFont()],
  define: process.env.VITEST
    ? {
        __TOKENS_CSS__: JSON.stringify(
          fs.readFileSync(
            path.resolve(__dirname, "./src/styles/tokens.css"),
            "utf-8"
          )
        ),
      }
    : undefined,
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          react: ["react", "react-dom", "react-router-dom"],
          query: ["@tanstack/react-query"],
          charts: ["recharts"],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
    exclude: ["node_modules", "dist", "e2e/**"],
  },
});
