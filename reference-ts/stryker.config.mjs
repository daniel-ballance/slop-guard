export default {
  packageManager: "pnpm",
  plugins: ["@stryker-mutator/vitest-runner"],
  testRunner: "vitest",
  vitest: {
    configFile: "vitest.config.ts",
  },
  mutate: ["src/domain/**/*.ts"],
  reporters: ["json", "clear-text"],
  jsonReporter: {
    fileName: "reports/mutation/mutation.json",
  },
  coverageAnalysis: "perTest",
  tempDirName: ".stryker-tmp",
  cleanTempDir: true,
  thresholds: {
    high: 90,
    low: 80,
    break: 80,
  },
};
