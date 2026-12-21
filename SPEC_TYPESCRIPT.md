# High-Trust Agentic Engineering — TypeScript & Optional React Implementation Spec

Concrete implementation spec for [CONCEPT.md](./CONCEPT.md) targeting **TypeScript 7 (native Go `tsc`) + Node.js 26 + pnpm 12 + VoidZero/Oxc Rust tooling** with **optional React 19 + React Compiler** support, 100% self-hosted.

See the [change verification contract](./VERIFICATION.md) and [reference area policy](./reference-ts/slop-guard.toml) for the mapping from a Git diff to required tests, coverage, live checks and deeper verification.

> **Status:** Empirically validated against Node.js 26.15.0, pnpm 12.29.0, TypeScript 7.0.2, Oxc (`oxc-parser`, `oxlint`, `oxlint-tsgolint`, `oxfmt`), Knip 6, Vitest 5, Stryker 10, Hono 5, Zod 4, Vite 8, React 19, and OpenTelemetry SDK Node 0.302. Every toolchain caveat below reflects live probe results rather than documentation assumptions.

---

## Core Baseline Decisions & Self-Hosted Definition

| Axis | Standard Choice | Rationale |
| :--- | :--- | :--- |
| **Runtime** | **Node.js 26** (pinned via `.node-version` / `engines`; `slop-guard-ts` CLI compiled to ESM JS supporting Node `>=22`) | Built-in `node:sqlite` (release candidate, zero flags), `fetch`, ESM-only (`"type": "module"`). Published CLI and server artifacts emit compiled JS because Node refuses type-stripping inside `node_modules` and cannot strip `.tsx`. |
| **Package Manager** | **`pnpm` 12** (`--frozen-lockfile`) + **`minimumReleaseAge: 10080`** (7 days) + **`allowBuilds:`** in `pnpm-workspace.yaml` | Strict phantom-dep isolation, content-addressable store, supply-chain release cooldown (enforced even under `--frozen-lockfile`), and explicit lifecycle build allowlist (`allowBuilds`, not deprecated `allowScripts`/`onlyBuiltDependencies`). |
| **Type Checking** | **TypeScript 7.0.x** (`tsc`, native Go compiler) with split root tsconfigs (`server`, `ui`, `tests`) | 10x faster strict checking; `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `noImplicitOverride`, `verbatimModuleSyntax`, `erasableSyntaxOnly`, `skipLibCheck: false`, plus `tsc --listFilesOnly` coverage check ensuring zero uncompiled source files. |
| **Lint & Format** | **`oxlint` (`--type-aware` via `oxlint-tsgolint`, `--deny-warnings`)** + **`oxfmt`** + **`rumdl`** (Markdown) + **`hadolint`** (Docker) | Sub-second Rust/Go linting + type-aware checks (`no-floating-promises`, `no-unsafe-type-assertion`, `import/no-cycle`, `react/rules-of-hooks`) with an explicit tested rule list (no conflicting `pedantic` or `react-perf` presets). |
| **Boundaries, Dead Code & Guardrails** | Isolated **`slop-guard-ts`** (`oxc-parser` AST + layer/purity rules + differential git ratchet) + **`knip`** (+ optional **`dependency-cruiser`** with TS 6.0.3 `packageExtensions` + non-empty graph canary) | `slop-guard-ts` owns unsuppressible syntax, comment, shim, anti-monolith, layer, pure-domain, and test-integrity rules directly (zero TS-7 silent-pass risk); `knip` catches dead files/exports/deps/types; `oxlint import/no-cycle` bans circular imports. |
| **Escape Hatch & Shims** | **`src/_shims/` quarantine** + `SHIM(<pkg>):` + `Remove when:` JSDoc | Zero `//`, non-JSDoc `/* */`, or body-level `/** ... */` comments in `src/`. Declaration-attached JSDoc `/** ... */` allowed with zero embedded directives. Lockfile-checked semver retirement against the owning importer in `pnpm-lock.yaml` v9 or `package-lock.json`. |
| **Validation & HTTP** | **`zod` v4** + **`Hono` v5** + **`@hono/node-server`** + native `fetch` with `AbortSignal.timeout()` | Strict boundary parsing (`z.strictObject`), immutable domain DTOs (`Readonly<...>` + validated `Object.freeze()` constructors), explicit outbound timeouts. |
| **Persistence** | **Direct `node:sqlite`** + explicit SQL migrations under `migrations/` (outside `src/`) | Zero ORM abstraction drift, atomic compare-and-swap (`WHERE status = ? AND version = ? RETURNING ...`), explicit `PRAGMA busy_timeout`, independent connections for real concurrency tests. |
| **Observability & Logging** | **Generic OpenTelemetry (`@opentelemetry/api` 1.10+, `@opentelemetry/sdk-node` 0.302+, `@opentelemetry/sdk-trace` 3.1+, `@opentelemetry/exporter-trace-otlp-proto`)** | Vendor-neutral OTLP export via non-blocking `new BatchSpanProcessor({ exporter })` + `batch.forceFlush()` + `sdk.shutdown()`, immutable `ScrubbingSpanExporter` wrapper projecting redacted copies, and structured JSON logging sharing the same scrubber. |
| **Testing & Verification** | **`Vitest` 5** + **`fast-check` 4** + **`Stryker` 10** (`@stryker-mutator/vitest-runner`) + **`Playwright`** (+ CDP + **`@axe-core/playwright`**) + **`tmux`** | Explicit `coverage.include`, `expect: { requireAssertions: true }`, structural XML JUnit gate, domain mutation testing, live isolated build + HTTP + CAS + OTLP + desktop/mobile browser/axe + PTY verification. |
| **Optional React Overlay** | **React 19** + **`babel-plugin-react-compiler`** (`@rolldown/plugin-babel` + Babel 7.29.x) + **Vite 8** + **`@testing-library/react`** | Strict compiler verification build (`panicThreshold: "all_errors"`), Oxlint Rules-of-Hooks, structural ban on raw `useEffect`/`useLayoutEffect`/`useInsertionEffect` outside bounded `hooks_paths`, ban on `dangerouslySetInnerHTML`/`innerHTML`, and gzip bundle budget. |
| **Version Control** | **`prek`** / **`lefthook`** + Conventional Commits + CODEOWNERS + branch protection | Fast frozen local hooks, machine-readable commit history, and owner approval on rubric/config/CI/migration/shim paths. |

**Self-hosted guarantee:** Zero SaaS telemetry, benchmarking, or cloud visual-diff lock-in. All OTLP exports target self-hosted collectors; all package installs honor `pnpm-lock.yaml`, `minimumReleaseAge: 10080`, and `allowBuilds`.

---

## TypeScript 7 & pnpm 12 Compatibility Matrix (Empirically Verified)

Every item below was verified on Node 26.15.0 + pnpm 12.29.0 + TypeScript 7.0.2:

1. **TypeScript 7 native Go `tsc` has no legacy JS Compiler API:**
   * `typescript@7.0.2` exports only `./lib/version.cjs` at `.` (`ts.createSourceFile` and `ts.parseConfigFileTextToJson` are `undefined`).
   * **`slop-guard-ts` uses `oxc-parser`** (native Rust ESTree/TS/TSX/comment parser), never `typescript`.
   * **`dependency-cruiser@18.9.1`** supports TS `<7.0.0 || >=7.1.0` and silently reports `"0 modules, 0 dependencies cruised"` with **exit 0** under TS 7.0.2! Therefore:
     * Primary layer & purity enforcement lives **inside `slop-guard-ts`** (AST-level) + `oxlint`'s `import/no-cycle` (cannot silently skip TS 7).
     * When `dependency-cruiser` is also enabled, pin its private compiler via `pnpm-workspace.yaml` `packageExtensions` (`typescript: "6.0.3"`) **and** enforce a permanent non-empty graph canary (`modulesCruised > 0` + negative fixture failing on a forbidden edge).
   * **`@stryker-mutator/core@10.1.1`** calls `ts.parseConfigFileTextToJson` and crashes on TS 7.0.2 unless given the same `packageExtensions` `typescript: "6.0.3"` compatibility pin **and** explicit `"plugins": ["@stryker-mutator/vitest-runner"]` in `stryker.config.mjs` (pnpm strict isolation hides implicit plugin discovery). Root `tsc` stays on **7.0.2**.
2. **pnpm 12 supply-chain configuration:**
   * Put `minimumReleaseAge: 10080` and `allowBuilds:` in **`pnpm-workspace.yaml`** (never `allowScripts` or `onlyBuiltDependencies`, which pnpm 12 ignores). Example:

     ```yaml
     minimumReleaseAge: 10080

     allowBuilds:
       esbuild: true
       protobufjs: false

     packageExtensions:
       'dependency-cruiser@18.9.1':
         dependencies:
           typescript: 6.0.3
       '@stryker-mutator/core@10.1.1':
         dependencies:
           typescript: 6.0.3
     ```

   * Pin only versions published **at least 7 days prior** so `pnpm install --frozen-lockfile` passes under its own `minimumReleaseAge: 10080` rule without bypassing cooldowns. Any emergency security-patch exception uses human-owned `minimumReleaseAgeExclude` in `pnpm-workspace.yaml`.
3. **Node 26 execution vs. distribution:**
   * Native type stripping refuses `node_modules/**/*.ts` (`ERR_UNSUPPORTED_NODE_MODULES_TYPE_STRIPPING`), cannot strip `.tsx`, and does not rewrite `.js` specifiers to `.ts`.
   * Therefore `slop-guard-ts` and production servers **emit compiled ESM JavaScript** (`dist/`) via `tsc` (`rewriteRelativeImportExtensions: true`), with executable `bin` pointing to `dist/cli.js`. Local standalone scripts executed directly by Node 26 use explicit `.ts` specifiers and `erasableSyntaxOnly: true`.
4. **Vite 8 + React Compiler typing:**
   * Wire `@vitejs/plugin-react` + `@rolldown/plugin-babel` with `reactCompilerPreset()` using **Babel 7.29.x + `@types/babel__core`** (Babel 8 causes strict `tsc` declaration mismatches with `babel-plugin-react-compiler`).
   * Because default React Compiler skips invalid components silently (exit 0), run a dedicated verification build with **`reactCompilerPreset({ panicThreshold: "all_errors" })`** alongside Oxlint's independent `react/rules-of-hooks`.

---

## Layer 1: Architecture, Boundaries & Anti-Monolith Design

### Canonical Layout (`src/` + `bootstrap/` Composition Root)

```text
repo/
├── .node-version                # 26
├── package.json                 # "type": "module", engines, scripts, locked deps
├── pnpm-lock.yaml               # Committed lockfile (v9.0; source of truth for shim retirement)
├── pnpm-workspace.yaml          # minimumReleaseAge, allowBuilds, workspace members, packageExtensions
├── slop-guard.toml              # Single canonical policy file ([ts] table)
├── waivers.toml                 # Optional dated human-approved waivers ([[waiver]])
├── tsconfig.base.json           # Shared strict compiler options
├── tsconfig.server.json         # NodeNext, types: ["node"], emits dist/server/
├── tsconfig.ui.json             # Bundler, DOM libs, jsx: "react-jsx", Vite types (when react = true)
├── tsconfig.tests.json          # Tests + scripts strict checking
├── .oxlintrc.json               # Explicit tested Oxlint + type-aware + optional React rules
├── .oxfmtrc.json                # Oxfmt deterministic formatting
├── .dependency-cruiser.cjs      # Optional graph check (gated on modulesCruised > 0 + canary)
├── knip.json                    # Dead files, unused exports, unused dependencies, unused types
├── migrations/                  # Explicit SQL migrations (OUTSIDE src/)
├── verification/                # feature_map.yaml, optional TLA+ & manifest.json
├── .github/CODEOWNERS           # Protects rubric, configs, workflows, tests, migrations, _shims
├── AGENTS.md                    # Thin Layer 4 entrypoint (< 60 lines)
├── src/
│   ├── _shims/                  # Quarantined upstream workarounds (SHIM(pkg): + Remove when: JSDoc)
│   ├── config/                  # Sole owner of process.env (Zod-validated typed config)
│   ├── telemetry/               # Generic OTel SDK, BatchSpanProcessor, ScrubbingSpanExporter, JSON logger
│   ├── domain/                  # PURE business logic (allowlisted imports + ZERO ambient impure globals)
│   ├── db/                      # Direct node:sqlite repositories, atomic CAS queries, pragma setup
│   ├── clients/                 # Outbound fetch wrappers with mandatory AbortSignal.timeout()
│   ├── services/                # Use-case orchestration over TypeScript interface ports
│   ├── interfaces/              # Inbound delivery adapters: api/ (Hono), cli/, ui/ (optional React)
│   └── bootstrap/               # Single composition root wiring concrete dependencies & shutdown
└── tests/
    ├── unit/                    # Pure domain, mocked fetch clients, positive-control OTel scrubbing
    ├── properties/              # fast-check arbitrary + stateful model-based tests
    ├── integration/             # Real HTTP + real SQLite + concurrent CAS + migration checks
    └── ui/                      # Optional React Testing Library behavioral tests (role locators)
```

### Enforcing Separation of Concerns & Preventing Monoliths

1. **Layered boundaries enforced directly in `slop-guard-ts` (`layer_rules` + `domain-purity` + `ui-forbidden-import`) and `oxlint` (`import/no-cycle`):**
   * `src/domain/**`: may import ONLY `src/domain/**` (resolving ESM `.js`/`.mjs`/`.cjs`/`.jsx` and extensionless specifiers to `.ts`/`.tsx`/`.mts`/`.cts` targets) and an explicit pure allowlist (`zod`), AND may NOT access ambient impure globals (`fetch`, `process`, `Date.now`, `new Date()`, `Math.random`, `crypto.randomUUID`, `setTimeout`, `setInterval`, `performance.now`, `window`, `document`, `localStorage`, `console`) — inject clocks/IDs/I/O through explicit ports.
   * `src/services/**`: depends only on `src/domain/**` and `src/telemetry/**` (ports for persistence/clients).
   * `src/interfaces/api/**`: depends on `src/domain/**`, `src/services/**`, `src/telemetry/**`, `src/_shims/**` — never `src/db/**` or `src/clients/**`.
   * `src/interfaces/ui/**` (browser boundary): forbidden from importing `node:*`, `src/db/**`, `src/clients/**`, `src/services/**`, `src/telemetry/**`, or `src/bootstrap/**` — consumes only browser-safe contracts (`src/domain/**` or `src/interfaces/ui/**`).
   * Package entry points, explicitly shipped files (including allowed tool configs), and local modules reachable from production receive production checks transitively. An entry point outside the scan root blocks without reading that target. Reaching a test-classified file or first-party code outside the scan is a blocking `layer-boundary-violation`. Tests still receive runner checks. All scanned modules receive shim retirement and ambient augmentation checks regardless of name.
   * The production graph, domain, UI, layer and shim checks share a local resolver. It follows static imports and re-exports, require and constant-folded imports, strips queries and fragments before percent decoding, and considers package imports, self and workspace exports, compiler paths and base URLs, extension substitutions and directory indexes. Existing data assets do not create code edges. A declaration imported with `?raw` is data only when its exact path is both excluded and protected. Ordinary imports of that declaration still count as code. Domain and shim grants must cover all viable targets. Domain, UI and layer checks inspect external package and builtin targets of every package `imports` condition, even when another condition resolves locally. Deny rules also compare unresolved path spellings. A relative path escaping the scan root is a blocking layer violation. The graph checks literal initializers of `let` import arguments, including bootstrap code. Computed runtime loaders cannot be fully modeled. Bare Node builtins and npm package names require an explicit domain allowlist entry even if a manifest maps them to domain code. Local grants use relative paths and local aliases. The `files` list in a package manifest honors ordered `!` exclusions without cancelling explicit entrypoints.
   * Only **`src/bootstrap/**`** wires concrete DB connections, clients, repositories, services, telemetry, and HTTP adapters.
   * Zero circular dependencies (`oxlint import/no-cycle`) and zero dead files/exports/deps (`knip`).
2. **Hard AST size & complexity caps (`slop-guard-ts` + `oxlint`):**
   * **File LOC cap:** ≤ 350 LOC in `src/` (`max_file_loc`), ≤ 600 LOC in `tests/` (`max_test_file_loc`).
   * **Function / Component LOC cap:** ≤ 60 LOC (`max_function_loc`, with distinct structural identities for anonymous callbacks and repeated method names in the differential ratchet).
   * **Max nesting depth:** ≤ 4 nested control-flow blocks (`max_nesting_depth`; flat `else if` unpenalized).
   * **Max public methods per class:** ≤ 12 (`max_public_methods`).
   * **Oxlint shape rules:** `complexity` (≤ 10), `max-params` (≤ 5).
3. **Junk-drawer bans + clone detection + type coverage:**
   * Ban `utils.ts`, `util.ts`, `helpers.ts`, `helper.ts`, `common.ts`, `misc.ts`, `*_utils.ts`, `*_helpers.ts`, and `utils/` / `helpers/` directories.
   * Per-occurrence 10-line normalized clone detection across `src/`. A `[[ts.generated_copies]]` table declares a repo-relative `source`, an array of `targets` and an optional single-line `header` (including `//`, excluding its LF). All must be scanned production files. Only exact replicas of the source prefixed by the declared header and LF leave clone comparison. The exact first-line header of a verified target is exempt from `no-comments`. Suppression directives remain banned. Missing or stale copies block and all other rules still apply. Protect the generator and its manifest.
   * `tsc --listFilesOnly` across root tsconfigs must cover 100% of tracked `.ts`/`.tsx` files under `source_roots` and `test_roots`.

---

## Layer 2: Static Guardrails (Zero-Token Enforcement)

### 1. Split Strict TypeScript 7 Configs

* **`tsconfig.base.json`**: `target: "ES2024"`, `strict: true`, `noUncheckedIndexedAccess: true`, `exactOptionalPropertyTypes: true`, `noImplicitOverride: true`, `noImplicitReturns: true`, `noFallthroughCasesInSwitch: true`, `noPropertyAccessFromIndexSignature: true`, `verbatimModuleSyntax: true`, `erasableSyntaxOnly: true`, `skipLibCheck: false`.
* **`tsconfig.server.json`**: extends base; `module: "NodeNext"`, `moduleResolution: "NodeNext"`, `types: ["node"]`, `rewriteRelativeImportExtensions: true`, `outDir: "dist/server"`, `rootDir: "src"`, includes server/shared `src/` (excludes `src/interfaces/ui/**`).
* **`tsconfig.ui.json`** (when `react = true`): extends base; `module: "ESNext"`, `moduleResolution: "Bundler"`, `lib: ["ES2024", "DOM", "DOM.Iterable"]`, `jsx: "react-jsx"`, `types: ["vite/client"]`, `noEmit: true`, includes `src/interfaces/ui/**` and shared browser-safe contracts.
* **`tsconfig.tests.json`**: extends base; `module: "NodeNext"`, `moduleResolution: "NodeNext"`, `jsx: "react-jsx"`, `types: ["node"]`, `allowImportingTsExtensions: true`, `noEmit: true`, includes `tests/**`, `scripts/**`, and root TS config files.

### 2. Explicit `oxlint` (`--type-aware --deny-warnings`) + `oxfmt`

* Configure explicit plugins (`typescript`, `unicorn`, `oxc`, `import`, `vitest`, plus `react` and `jsx-a11y` when React is enabled) rather than broad conflicting presets:
  * **Do NOT enable `pedantic`** (conflicts on `max-lines` 300 vs 350 and `max-lines-per-function` 50 vs 60) or **`react-perf`** (contradicts React Compiler by demanding manual memoization).
  * Explicitly enable `typescript/no-floating-promises`, `typescript/no-misused-promises`, `typescript/no-unsafe-type-assertion`, `typescript/no-explicit-any`, `typescript/no-non-null-assertion`, `import/no-cycle`, `complexity`, `max-params`, and (for React) `react/rules-of-hooks`, `react/exhaustive-deps`, `react/no-danger`, `react/no-array-index-key`, while disabling legacy `react/react-in-jsx-scope`.
* Format deterministically with **`oxfmt --check`**.

### 3. Unsuppressible AST Guardrails (`slop-guard-ts`)

* **Strict comment & directive ban (`no-comments`, `no-inline-suppression`):**
  * Inspect `oxc-parser` comment ranges independently of AST nodes; parse errors (`syntax-error`) are ALWAYS blocking and non-waivable.
  * Ban ALL `//` comments, non-JSDoc `/* ... */` comments, `/***/` / `/*** ... */` pseudo-JSDoc, JSX `{/* ... */}` / `{/** ... */}`, and **body-level `/** ... */` comments**. A `#!` line is not a comment. Checked JavaScript (a `.js`/`.mjs`/`.cjs` file that passes `no-untyped-js-in-src`) has no type syntax of its own, so inside its bodies a JSDoc block is allowed when every line is a bare type tag (`@type`, `@satisfies`, `@param`, `@returns`, `@this`, `@template`, each with an optional `{type}` and name and no prose); the same block stays banned in TypeScript files and in unchecked JavaScript.
  * Allow JSDoc (`/** ... */`) **ONLY** when immediately attached to a declaration (module-top comment, `export`, `function`, `class`, `interface`, `type`, `enum`, method/property/field, constructor parameter property, or top-level `const`/`let`/`var`) — mirroring Python's docstring-position rule.
  * Ban suppression directives **inside any comment including declaration JSDoc** outside `_shims/`: `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `oxlint-disable`, `eslint-disable`, `biome-ignore`, `istanbul ignore`, `v8 ignore`, `c8 ignore`, `Stryker disable`.
  * Explicit tiny magic-comment allowlist (default: `/* @__PURE__ */`, `/* @__NO_SIDE_EFFECTS__ */`, `/* @vite-ignore */`, and `/// <reference types="vite/client" />` in allowlisted ambient `vite-env.d.ts`). Hashbangs (`#!/usr/bin/env node`) at byte 0 are allowed.
* **Escape-hatch bans outside canonical `shim_paths`:**
  * `no-any-outside-shims`: `TSAnyKeyword` in any position (`: any`, `any[]`, `Record<string, any>`, `<T = any>`, `as any`, `<any>x`).
  * `no-unsafe-cast-outside-shims`: `as unknown as T` (including parenthesized `(x as unknown) as T` and angle-bracket casts) while permitting `as const` and `satisfies`.
  * `no-non-null-assertion-outside-shims`: `x!` (`TSNonNullExpression`) and definite-assignment `x!: T`.
  * `no-dynamic-eval-outside-shims`: `eval(...)`, `(0, eval)(...)`, `globalThis.eval(...)`, `globalThis["eval"](...)`, `window["eval"](...)`, `new Function(...)`, `Function(...)`, `globalThis.Function(...)`, `node:vm`, `require(...)`, `createRequire(...)`. A verified `node:module` factory result may be used exclusively for `.resolve(...)`, directly or via a nonescaping local `const`.
  * `no-global-mutation-outside-shims`: `globalThis[k] = ...`, `Object.assign(globalThis, ...)`, `Reflect.set(...)`, namespace mutation.
  * `no-dynamic-import`: `import(...)` outside `bootstrap_paths` (except literal-specifier `import("./...")` inside `ui_paths` when `react = true`, supporting `React.lazy` route splitting).
  * `no-untyped-js-in-src` — Parse and check every production JS file, even unlisted legacy files. Prefer exact repo-relative filenames in `allowed_js_paths`. A trailing slash grants a directory. Its JS files must start with `// @ts-check` (after an optional hashbang) and contain no `any`, `*` or `Function` in JSDoc type positions (a property named `any` is allowed), `@ts-ignore`, `@ts-expect-error` or `@ts-nocheck`. Prose mentioning “any” is fine. Full and differential scans use the same static check. The ratchet can grandfather existing findings. Run the repository’s own type check to detect type errors with its project settings, declarations and sibling modules.
  * `no-ambient-escape-outside-shims`: `.d.ts`/`.d.mts`/`.d.cts` files, `declare module`, `declare global`, ambient `declare function`, or ambient `declare` variable/class declarations outside allowlisted ambient files (e.g., `src/vite-env.d.ts`) or `shim_paths` (overloads require a same-scope implementation and `declare const <id>: unique symbol` brands require a non-global module-local name used exclusively in type positions).
* **Shadow-config, lockfile & visibility integrity (ALWAYS blocking, non-waivable):**
  * `no-shadow-tool-config`: reject nested `.oxlintrc*`, `oxlint.config.*`, `.oxfmtrc*`, `tsconfig*.json`, `eslint.config.*`, `.eslintrc*`, `biome.json*`, `vitest.config.*`, `vite.config.*`, `stryker.config.*`, `knip.*`, `playwright.config.*`, `babel.config.*`, `.dependency-cruiser.*`, `.npmrc`, `.pnpmfile.cjs`, `slop-guard.toml`, `waivers.toml`, or unallowlisted `package.json` inside root / `source_roots` / `test_roots` (auto-allowing declared `pnpm-workspace.yaml` / `"workspaces"` member `package.json` and `tsconfig.json` files, plus exact repo-relative paths declared in the selected policy’s `[ts].extra_allowed_tool_configs`).
  * The root `.editorconfig` is allowed by default. Nested copies require an exact allowance.
  * `conflicting-lockfiles`: a project keeping both `pnpm-lock.yaml` and `package-lock.json` must declare `[ts].authoritative_lockfile = "pnpm-lock.yaml"` (or `"package-lock.json"`) in `slop-guard.toml`. A missing declared lock, invalid supported format, malformed importer/package mapping or competing unsupported root locks block even without shims. A single Yarn, Bun or shrinkwrap lock allows ordinary checks and dated reviews. Version-based shim retirement still requires a supported resolver. Nested member lockfiles, member `pnpm-workspace.yaml` files, and manifests with `overrides` require an exact `extra_allowed_tool_configs` entry.
  * `tracked-gitignored-file`: block tracked files matched by repository `.gitignore` rules using `git ls-files -c -i --exclude-per-directory=.gitignore`. Global Git configuration is disabled. Personal exclusions from `.git/info/exclude` or `core.excludesFile` neither hide files nor trigger the rule.
  * `empty-role-path`: block when a configured role path (`domain_paths`, `ui_paths`, `hooks_paths`, `bootstrap_paths`, `sanitizer_paths`) matches zero files (prevents vacuous greens like default `src/interfaces/ui` on Electron's `src/renderer`).
  * `protected_paths` / `extra_protected_paths` default to guardrail and gate files (`slop-guard.toml`, `waivers.toml`, `scripts/check.ts`, `scripts/check.sh`, `.github`) for symlink checks, `.sh` runner-filter scans, and `?raw` declaration guards. Tool allowlist entries are exact, case-sensitive file names. Use repository-relative paths without traversal or globs.
  * Workspace patterns support literal segments and `*` matching one directory per segment, including `packages/*/*`. Negation patterns and unsupported wildcard forms fail configuration. Doctor can locate the enclosing npm workspace from a member.
  * Differential checks block changed JS, TS, and Svelte code outside the configured or inferred source and test roots (`missing-src-tree`). Exact tool configs in `allowed_tool_configs` are omitted from unscanned code in both `check` and `doctor`.
  * Explicit `exclude_paths` apply to discovery in both trees, with or without Git. Outside Git, dependency and build directories are skipped by default. Inside Git, visibility checks always descend into directories with tracked files. A directory with no tracked files can be skipped when repository `.gitignore` matches it, it ignores itself, or its name is `node_modules`, `venv`, `.venv`, `.hg`, `.stryker-tmp` or `coverage`. A single NUL-delimited `git check-ignore -v` query identifies matching rule sources for the scan. Embedded Git repositories, including bare repositories in ignored output, still block. The embedded repository check skips excluded `node_modules` trees. Symlinked policies, waivers, tool configs, and protected paths are refused (`escaping-symlink`).
  * Workspace test discovery & visibility: auto-discovers root and per-workspace `tests/`, `test/`, and `__tests__/` directories and classifies co-located `*.test.*`/`*.spec.*` files as tests; `doctor` reports both unsupported UI extensions (`.svelte`, `.vue`, `.astro`, with optional `fail_on_unsupported_extensions = true`) and first-party JS/TS files outside `source_roots`/`test_roots` (`unscannedCodeFiles`).
* **The sole sanctioned outlet (`src/_shims/`):**
  * Exact canonical `shim_paths` prefix; barrel `index.ts` restricted to pure local `export` re-exports only (no external package re-export laundering). There is no limit on the number of shims.
  * Every shim module requires a leading JSDoc with `SHIM(<pkg>): <concrete reason>` and `Remove when: <pkg> >= <semver>` (where `<pkg>` matches `SHIM(<pkg>)`) OR `Remove when: review-by: YYYY-MM-DD`.
  * **Importer-scoped lockfile resolution (`pnpm-lock.yaml` v9 & `package-lock.json` v2/v3):** resolve the shim's owning workspace importer's direct/installed dependency version (stripping peer suffixes like `1.2.3(react@19.3.1)`), reject `workspace:`/`link:`/`file:`/unresolvable/ambiguous targets and unsupported lockfiles (`yarn.lock`, `bun.lock`), and evaluate retirement against **each revision's own locks**. With two supported root locks, a trigger met by either one retires the shim even if the other lock is authoritative. Unresolved versions fail closed. Weakening or removing a surviving shim’s retirement trigger (including across renames or moves alongside deletions) is reported as a semantic policy-weakening notice under `--base` for PR review. Deleting the shim or tightening its trigger in place produces no notice. The pnpm parser validates every version 9.0 YAML document. It accepts package manager and config dependency preambles and resolves versions from the final workspace document.

### 4. Optional React Guardrails (`react = true` in `slop-guard.toml`)

Enabled **only** when a project opts into React (`react = true`):

* **`no-raw-use-effect`:** Bans `useEffect`, `useLayoutEffect`, and `useInsertionEffect` outside `hooks_paths` and `shim_paths` — resolving direct imports, aliased imports (`useEffect as fx`), default/namespace imports (`React.useEffect`, `React["useEffect"]`), and destructuring (`const { useEffect: fx } = React`) without flagging unrelated objects. Also enforces **`max_hooks_files`** (default `5`) so effects cannot be laundered through proliferation of wrapper hooks.
* **`no-dangerously-set-inner-html`:** Bans `dangerouslySetInnerHTML` in JSX props, object spreads (`<div {...{ dangerouslySetInnerHTML }} />`), `createElement` props, plus `.innerHTML`, `.outerHTML`, and `.insertAdjacentHTML()` outside `sanitizer_paths` / `shim_paths`.
* **`no-jsx-inline-comment`:** Bans JSX `{/* ... */}` and `{/** ... */}` comments.
* **`no-array-index-key`:** Tracks the actual `.map((item, idx) => ...)` second-parameter binding into `key={idx}` or template literals `key={\`row-\${idx}\`}`.
* **`no-manual-memo-with-compiler`** (when `react_compiler = true`): flags redundant `useMemo`/`useCallback`/`React.memo` outside `hooks_paths` / `shim_paths`.
* **React Compiler strict verification:** Build with `reactCompilerPreset({ panicThreshold: "all_errors" })` in CI so any unoptimizable component fails loudly.

---

## Layer 3: Verification, Telemetry, Live Proof & Formal Escalation

### 1. Unit, Property & Anti-Gaming (`Vitest` 5 + `fast-check` 4)

* Configure Vitest with `restoreMocks: true`, `clearMocks: true`, `sequence: { shuffle: true }`, **`expect: { requireAssertions: true }`**, explicit `include: ["tests/**/*.test.{ts,tsx}"]`, explicit `exclude: ["**/node_modules/**", "**/dist/**", "**/.stryker-tmp/**", "**/artifacts/**"]`, and **`coverage: { provider: "v8", include: ["src/**/*.{ts,tsx}"], thresholds: { lines: 85, branches: 85, functions: 85, statements: 85 } }`** (pinned matching `@vitest/coverage-v8`).
* **Anti-gaming checks (`slop-guard-ts` + structural JUnit XML gate, supporting both Vitest and `node:test`):**
  * Ban `.skip`, `.only`, `.todo`, `.fails`, `skipIf`, `runIf`, `ctx.skip()`, `ctx.todo()`, subtest skips (`t.test.skip`, `t.test(..., { skip })`), `xit`, `xdescribe`, `xtest`, `fit`, `fdescribe`, active or dynamic options-object `{ skip }` / `{ only }` / `{ fails }` / `{ todo }` (including empty string reasons and allowing explicit false or unshadowed undefined), empty `test.each([])` / `it.each([])` / `describe.each([])`, aliased `vitest` and default-imported `node:test` skips, and `vi.stubEnv("VITEST", ...)` in tests.
  * Ban `process.env.VITEST`, `process.env.NODE_TEST_CONTEXT`, `import.meta.vitest`, `process.env.NODE_ENV === "test"`, `import "vitest"`, and `import "node:test"` inside `source_roots`.
  * The opaque first-argument check for two-argument calls applies only to `node:test` bindings. Literal and template strings, string annotations, `for...in` keys, elements of string arrays, and keys from `Object.keys` or destructured `Object.entries` are names. Explicit skip options remain subject to the runner rules.
  * Test debt is keyed by suite, test, flag and normalized expression (including enclosing conditions). Node callbacks, optional options objects, spreads, aliases, destructured modifiers, successful early exit and runner filters in tests, production scripts, protected shell scripts and package commands are checked. A conditional skip cannot pay for an unconditional skip or another test. Ratchet fingerprints use full SHA-256 digests. Waived findings are counted separately from resolutions.
  * Ban behavioral tests from reading production code files under `source_roots` via `fs.readFileSync`/`readFile`/`readdirSync` (checking the final resolved path before exempting temporary fixtures and non-code data such as `.json` and `.md`).
  * Static detection of skips, early exits and source reads is best-effort. Runtime-built names and reflection can evade it. The backstops are the JUnit gate with zero skips and count reconciliation, the mutation gate and human review. Runner flags in JavaScript and TypeScript are checked in process launches and `NODE_OPTIONS` assignments or environment objects. Reading fixtures under a test root is allowed even when the source root contains that test root.
  * **Structural JUnit XML gate** — Repeat `--junit <xml>` for multiple reports. Supply one positive integer `--min-tests` per report in order or omit all floors (default 1 each). Missing paths, duplicate files (including hard links) and unmatched floors are usage errors. JSON uses `gates.junit` for one report or `gates.junit_reports` keyed by argument for several.
  * Validate XML without external entities. Reject nonpassing outcomes, failed Node summaries, file placeholders, inconsistent counts, and duplicate identities across the report (canonical file, suite ancestry, class and name). Node suite headers count direct children. Node reports a parent with `t.test` children as a suite in XML and a test in its summary. Require `pass = tests`, zero nonpassing outcomes, and `tests + suites = testcase leaves + XML suites`. The summary must include at least as many tests as leaves and at most as many suites as XML suites. For legacy summaries without a suite count, require one test per leaf. Only pytest suites with named cases may report a larger header count for passing subtests. Only testcase leaves count toward the floor. Claimed files must belong to the discovered test inventory, including co-located tests. Reports older than the newest test file produce a warning.
  * XML and mutation snapshots cannot attest to complete execution, assertions, fresh tests or unfiltered selection. CI must verify runner exits separately, fix arguments and environment, check expected test inventory, and bind fresh artifacts in trusted storage to this exact run, source, tests and config.
* **Property & stateful testing (`fast-check` 4):** Use `fc.assert(fc.property(...))` and `fc.commands` / `fc.modelRun` for domain invariants and state transitions with deterministic logged seeds.

### 2. Ratcheted Mutation Testing (`Stryker` 10 + `@stryker-mutator/vitest-runner` or command runner)

* Scope strictly to pure `src/domain/**/*.ts` (or explicitly configured `domain_paths`) in Tier 3 / nightly, with explicit `"plugins": ["@stryker-mutator/vitest-runner"]` and TS 6.0.3 `packageExtensions` pin (or Stryker's built-in `command` runner for `node --test` suites).
* Default report path: `reports/mutation/mutation.json`.
* Parse via `slop-guard-ts check --stryker-report <json> --stryker-min-score 0.80`:
  * Require unique mutant IDs and canonical file keys, regular files inside the production inventory and matching source snapshots. Verify coverage of all executable domain files (including JavaScript), and count `files[*].mutants` statuses (`Killed`, `Timeout`, `Survived`, `NoCoverage`, `CompileError`, `RuntimeError`, `Ignored`, `Pending`).
  * Treat `Killed + Timeout` as detected (mutants in loops legitimately time out); fail loudly on `total === 0`, `killed === 0`, `CompileError > 0`, `RuntimeError > 0`, `Pending > 0`, `NoCoverage > 0`, or `Ignored > 0`.
  * Compute score over full denominator `(Killed + Timeout) / (Killed + Timeout + Survived + NoCoverage + CompileError + RuntimeError + Ignored)` and independently enforce the floor over `domain_paths` files so non-domain files cannot pad domain scores.

### 3. Generic OpenTelemetry & Immutable Exporter Scrubbing

* Pure libraries depend on **`@opentelemetry/api` only**.

* Services wire `@opentelemetry/sdk-node` (`0.302.x`) + `@opentelemetry/sdk-trace` (`3.1.x`) + `@opentelemetry/exporter-trace-otlp-proto`:

  ```ts
  const scrubbedExporter = new ScrubbingSpanExporter(rawOtlpExporter);
  const batchProcessor = new BatchSpanProcessor({ exporter: scrubbedExporter });
  const sdk = new NodeSDK({ spanProcessors: [batchProcessor] });
  sdk.start();
  ```

* On `SIGTERM`/`SIGINT`, call `await batchProcessor.forceFlush()` then `await sdk.shutdown()`.

* **`ScrubbingSpanExporter`** projects immutable sanitized copies of every `ReadableSpan` before export — scrubbing span names, attributes (including arrays/nested structures), events (including exception messages & stack traces), links, resource attributes, and status descriptions against both sensitive key names (`api_key`, `authorization`, `bearer`, `password`, `secret`, `token`, `email`) and value regexes (`Bearer ...`, `sk-...`, emails). Structured JSON logs share the exact same sanitizer.

* **Positive-control proof:** Verify inside a disposable local test that disabling scrubbing leaks the canary secret + email, while enabling scrubbing preserves a benign control marker, emits `[Scrubbed`, and leaves zero raw leaks in decoded OTLP spans or logs (never writing raw canary payloads into uploaded proof artifacts).

### 4. Live Verification Harness (`verification/feature_map.yaml` + `scripts/verify-live.ts`)

* Build compiled server (`dist/server/`) + production UI bundle (`dist/ui/`), verify deterministic **gzip bundle budget** (e.g., main JS gzip ≤ 150 KB), and boot inside an **isolated temp directory** with a hermetic environment (stripping ambient `OTEL_*`/`APP_*` vars), running explicit SQL migrations and booting an ephemeral local OTLP receiver + HTTP server over ephemeral TCP:
  * Real HTTP CRUD, readbacks, concurrent CAS transition races across **independent SQLite connections/workers** (`[200, 409]` + persisted final state check), and server-restart persistence.
  * Live **Playwright + Chrome DevTools Protocol (CDP) + `@axe-core/playwright`** against the built React UI in **fresh desktop (`1280x800`) and mobile (`390x844`) contexts** with separate trace archives: dynamic inputs, `POST` network verification, independent backend `GET` readback, keyboard navigation & focus management, loading/error/empty-state UI verification (distinguishing expected negative-journey HTTP 4xx from unexpected network errors), reduced-motion check, zero `console.error`/`pageerror`/`requestfailed`, **zero critical/serious axe-core violations**, non-empty CDP `Performance.getMetrics`, and recorded browser/Chromium version compatibility.
  * Live **`tmux` PTY** verification for CLI + server boot + `Ctrl-C` clean shutdown and verified `tmux has-session` teardown on every exit path (including failures).
  * Optional V8 CPU profile capture (informational/Tier 3, non-gating on runner wall-clock variance).
  * **Provenance-stamped proof bundle (`artifacts/live/<run-id>/`)** always emitted: `summary.md`, `report.json` (`commitSha`, `policySha`, `guardVersion`, `pnpmLockSha256`, `featureMapSha256`, artifact hashes, Node/Chromium versions, bundle gzip bytes, query counts, decoded OTLP span summary, CDP metrics, axe summary), desktop/mobile screenshots & traces, and `tmux` capture.

### 5. Opt-In Formal Verification (Tier 3 `--formal`)

Projects with critical state machines can opt in to the [shared conformance gate](./README.md#model-conformance). The reference opts in on every check. Only `--formal` requires Java and re-exports the model using pinned TLC.

#### Order conformance

The [two-actor model](./reference-ts/verification/OrderState.tla) separates reservation, HTTP send, downstream acceptance, local confirmation and rollback. It bounds dispatch to two attempts. [Replay](./reference-ts/scripts/conformance/) drives the actual order service, SQLite repository and HTTP client with a controlled transport. It checks every graph route, competing confirmation and cancellation during a reservation, and all 72 one- and two-command sequences generated independently of the graph.

The recipient must deduplicate by stable order ID. A lost response can leave an accepted order locally eligible for retry or cancellation. The reference verifies its simulated recipient and detects duplicate effects when deduplication is disabled. It also detects a missing local rollback. An actual downstream system must independently honor the same contract.

After reconciling a model change, run `node scripts/conformance/main.ts --export-graph` in `reference-ts/`. Review the graph and printed `transitions_sha256` before changing the manifest. Run `node scripts/conformance/main.ts --update` to refresh only covered file hashes, then `node scripts/check.ts --live --mutate --formal`.

---

## Layer 4 & 5: Governance, Protected Paths & Independent Acceptance

| Protected Surface | Enforcement Mechanism | Human Approval Trigger |
| :--- | :--- | :--- |
| `slop-guard.toml`, `waivers.toml`, `scripts/check.*`, `.github/**` | `.github/CODEOWNERS` + branch protection + isolated static check `--base <base-sha>` + semantic `policy_weakenings` notices | Owner reviews policy, CI, or gate weakenings once at PR merge time |
| `src/_shims/**`, `migrations/**`, `verification/feature_map.yaml` | `.github/CODEOWNERS` + lockfile semver retirement & migration verification | Human review of workaround justification, expiry, or schema change |
| Acceptance & regression | Live verification driver executes compiled artifacts against `feature_map.yaml`; differential `--base` ratchet blocks new debt while permitting brownfield shrinkage | Every PR must ship verifiable proof artifacts without mutating the rubric |

---

## Standalone Distribution & CLI Parity (`slop-guard-ts`)

Do **not** install `slop-guard-ts` inside the guarded repository's `package.json` or `pnpm-lock.yaml`. Ship it as a compiled ESM Node `>=22` package under `ts/` using only audited minimal dependencies (`oxc-parser`, `semver`, `smol-toml`, `yaml`, `fast-xml-parser`).

### Consumer installation

Build a pinned commit in a separate checkout. In its `ts/` directory run `pnpm install --frozen-lockfile --ignore-scripts` and `pnpm run build`, then `node dist/cli.js check /path/to/repository`. The full contributor gate (`pnpm run check`) requires pnpm.

For local evaluation only, a disposable checkout can use `npm install --ignore-scripts --package-lock=false --no-audit --no-fund` followed by `npm run build`. This skips the frozen dependency graph. Use the pinned pnpm route for CI.

### Single Policy File (`slop-guard.toml`) & Python Parity

* **One canonical file:** `slop-guard.toml` at repo root using a `[ts]` table (polyglot repos can coexist cleanly with `[python]`—`slop-guard-ts init` preserves existing tables and appends `[ts]` idempotently—without touching `package.json` on every dependency bump), plus `waivers.toml` (`[[waiver]]` with `rule`, `path`, `reason`, `expires`). A waiver ends at the start of its `expires` date in UTC, as does a shim `review-by` deadline; the Python engine uses the same boundary.
* Review the policy generated by `init` before adoption. It can add individual tracked package entry points to `source_roots` and exact tracked tool configs to `extra_allowed_tool_configs`. It also identifies literal compiler exclusions imported as raw text, protecting the exact declaration paths it excludes and listing any matching package manifests explicitly.
* Without `--base`, scan the working tree under its local policy. Repeating `--base` is a usage error. A target without its own policy below an enclosing policy or workspace fails with exit 2 and identifies the enclosing root.
* With `--base B`, load working-tree policy, waivers, manifests, and workspace roots, compare code debt against the merge base under that policy, and report any **semantic policy weakening** vs commit B as a non-blocking notice (`Notice  Policy weakened vs <sha> (review in PR):` in CLI text, `policy_weakenings` in JSON).
* Semantic weakenings detected against `--base B` include raised caps (`max_file_loc`, `max_test_file_loc`, `max_function_loc`, `max_nesting_depth`, `max_public_methods`, `max_hooks_files`, clone thresholds), expanded `disabled_rules`/`exclude_paths`/allowlists, removed `source_roots`/`test_roots`/`domain_paths`/`layer_rules`, disabled flags (`react`, `react_compiler`, `fail_on_unsupported_extensions`), added or extended waivers, lowered verification `min_tests`/`mutation_score`, changed/removed `runner`, removed verification areas/tests/checks/gates/regressions/`profile_checks`, weakened `verification/manifest.json`, weakened shim retirement triggers, and policy removal. Everyday build edits (`package.json`, lockfiles, `tsconfig.json`, `vite.config.ts`, `vitest.config.ts`, `.gitignore`) and tightening changes produce zero notices.
* Switching `verification.runner` to the exact generated `verification/run-guard` launcher emits the annotated notice `verification.runner changed (target: verification/run-guard; review launcher and tasks)` without exempting the change from PR review.
* `slop-guard-ts doctor` includes a `warnings` array in JSON output and prints `warning:` lines in text output when removed rules (such as `shim-budget-exceeded`) appear in `disabled_rules`.
* JSON retains `policy_source` (`"worktree"`), `policy_sha` (commit B when `--base` is set, otherwise `null`), and `policy_weakenings` (array of strings, empty when no policy weakening occurred).

### CLI and Automation

* Commands include `init`, `check`, `plan`, `verify`, `evidence`, `explain`, and `doctor`. Check supports `--json`, `--base`, `--junit`, `--min-tests`, `--conformance-report`, `--stryker-report`, and `--stryker-min-score`. Init supports `--dry-run`, `--github`, `--profile`, and `--react`.
* `--protect-configs` and `--allow-config-changes` are removed; passing either exits 2 directing reviewers to PR-boundary `CODEOWNERS` review and non-blocking policy-weakening notices.
* Exit codes are 0 for success, 1 for violations, and 2 for CLI, configuration, or Git errors.
* Each engine uses its own finding messages. JSON findings share the Python shape (`rule`, `path`, `line`, `symbol`, `fingerprint`, `metric_value`, `blocking`, `message`) and rule IDs such as `syntax-error`, `no-shadow-tool-config`, `max-file-loc`, `max-function-loc`, `max-nesting-depth`, `max-class-methods`, `no-junk-drawer-module`, `no-duplicate-blocks`, `domain-purity`, `shim-*` and `waiver-expired`.
* **Strict Git trust (no silent fallbacks):**
  * Resolve `--base` once via `git rev-parse --verify --end-of-options <ref>^{commit}` — **fail with exit 2** if the ref does not exist (never treat a bad ref as empty config!).
  * Require explicit `git merge-base` resolution for `--base` — **fail with exit 2** on shallow/unrelated history rather than silently falling back.
  * Use NUL-delimited Git paths (`-z`), canonical repo-relative POSIX paths, and reject escaping symlinks.
* **Trusted GitHub Action (`ts/action.yml`):**
  * Lives at `ts/action.yml` (valid GitHub composite action path, consumed via `uses: owner/slop-guard/ts@<commit-sha>`).
  * Installs the scanner into `$RUNNER_TEMP` with `--ignore-scripts` and sanitized npm/pnpm config (zero PR `.npmrc` or `minimumReleaseAge` inheritance!), passes the target checkout path as an argument, and never executes PR-controlled JS configs or lifecycle scripts.
* **Thin opt-in adoption skill (`skills/slop-guard-adopt-ts/SKILL.md`):**
  * Guides staged brownfield adoption (running `doctor` first to inspect workspace layout and uncovered extensions like `.svelte`, running `init --dry-run` with `--react` only when React is present, verifying `--base origin/main`, and progressively enabling stricter checks over subsequent PRs).

---

## Known limitations

* Static analysis of dynamic imports in bootstrap code can miss targets assigned through a reassigned or initially uninitialized `let`, or through `var`.
* Destructuring a rest parameter, as in `test("x", (...[t]) => t.skip())`, can evade static skip detection. The JUnit gate still rejects the reported skip.
* Working-tree paths are decoded as UTF-8. Names containing invalid byte sequences can be missed on disk.

## Verification Cadence

| Tier | Trigger | Checks |
| :--- | :--- | :--- |
| **1. Fast Inner Loop** | Every edit / pre-commit | `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `tsc` (server/ui/tests), `slop-guard-ts check .`, `vitest run tests/unit` |
| **2. PR Merge Gate** | Every PR | **Job 1 (Trusted Static, `ts/action.yml`):** `slop-guard-ts check --base <sha>`. **Job 2 (Project Execution):** `pnpm install --frozen-lockfile`, `tsc` + `--listFilesOnly` coverage, `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `knip`, optional `dependency-cruiser` (gated on `modulesCruised > 0` + canary), strict React Compiler verification build (`panicThreshold: "all_errors"`), `rumdl`, `vitest run --coverage --reporter=junit`, `slop-guard-ts check --junit`, live verification (`scripts/verify-live.ts` — HTTP/CAS/restart/OTLP/Playwright+CDP+axe/bundle-budget/tmux), `pnpm audit --audit-level=high`, `hadolint` |
| **3. Heavy / Nightly Gate** | Nightly / critical paths | Tier 2 + ratcheted **Stryker 10** domain mutation gate (`slop-guard-ts check --stryker-report`) + optional V8 CPU profile + opt-in TLA+ `--formal` gate |
