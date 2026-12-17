/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: "no-circular",
      severity: "error",
      from: {},
      to: { circular: true },
    },
    {
      name: "domain-is-pure",
      severity: "error",
      from: { path: "^src/domain" },
      to: { pathNot: ["^src/domain", "node_modules/zod/"] },
    },
    {
      name: "services-no-db-clients-interfaces",
      severity: "error",
      from: { path: "^src/services" },
      to: { path: "^src/(db|clients|interfaces|bootstrap)" },
    },
    {
      name: "api-no-db-clients-bootstrap",
      severity: "error",
      from: { path: "^src/interfaces/api" },
      to: { path: "^src/(db|clients|bootstrap)" },
    },
    {
      name: "ui-browser-only",
      severity: "error",
      from: { path: "^src/interfaces/ui" },
      to: { path: "^src/(db|clients|services|telemetry|bootstrap|config)|^node:" },
    },
    {
      name: "ui-no-node-core",
      severity: "error",
      from: { path: "^src/interfaces/ui" },
      to: { dependencyTypes: ["core"] },
    },
  ],
  options: {
    doNotFollow: { path: "node_modules" },
    tsConfig: { fileName: "tsconfig.tests.json" },
    tsPreCompilationDeps: true,
    enhancedResolveOptions: {
      exportsFields: ["exports"],
      conditionNames: ["import", "types", "default"],
      mainFields: ["module", "main", "types"],
    },
  },
};
