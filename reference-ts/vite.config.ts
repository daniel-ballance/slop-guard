import babel from "@rolldown/plugin-babel";
import react, { reactCompilerPreset } from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const strictCompiler = process.env["REACT_COMPILER_STRICT"] === "1";

export default defineConfig({
  plugins: [
    react(),
    babel({
      presets: [
        reactCompilerPreset({
          panicThreshold: strictCompiler ? "all_errors" : "none",
        }),
      ],
    }),
  ],
  build: {
    outDir: "dist/ui",
    emptyOutDir: true,
    sourcemap: false,
  },
});
