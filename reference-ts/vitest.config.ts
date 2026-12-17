import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["tests/**/*.test.{ts,tsx}"],
    exclude: [
      "**/node_modules/**",
      "**/dist/**",
      "**/.stryker-tmp/**",
      "**/artifacts/**",
      "**/reports/**",
    ],
    restoreMocks: true,
    clearMocks: true,
    sequence: {
      shuffle: true,
    },
    expect: {
      requireAssertions: true,
    },
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: [
        "src/vite-env.d.ts",
        "src/_shims/**",
        "src/domain/ports.ts",
        "src/interfaces/ui/main.tsx",
        "src/interfaces/cli/main.ts",
      ],
      thresholds: {
        lines: 85,
        branches: 85,
        functions: 85,
        statements: 85,
      },
    },
  },
});
