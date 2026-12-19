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
├── slop-guard.approval          # Owner approval of the current protected changes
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
  * `conflicting-lockfiles`: a project keeping both `pnpm-lock.yaml` and `package-lock.json` must declare `[ts].authoritative_lockfile = "pnpm-lock.yaml"` (or `"package-lock.json"`) in the selected policy. Both locks remain protected. A missing declared lock, invalid version, malformed importer/package mapping or unsupported root lock (including npm-shrinkwrap.json) blocks even without shims. Existing npm locks of declared members are recognized. Other nested lockfiles, member pnpm-workspace.yaml files and manifests with overrides require an exact `extra_allowed_tool_configs` entry.
  * `tracked-gitignored-file`: block tracked files matched by repository `.gitignore` rules using `git ls-files -c -i --exclude-per-directory=.gitignore`. Global Git configuration is disabled. Personal exclusions from `.git/info/exclude` or `core.excludesFile` neither hide files nor trigger the rule.
  * `empty-role-path`: block when a configured role path (`domain_paths`, `ui_paths`, `hooks_paths`, `bootstrap_paths`, `sanitizer_paths`) matches zero files (prevents vacuous greens like default `src/interfaces/ui` on Electron's `src/renderer`).
  * `protected-config-modified` always blocks unapproved policy and waiver changes with `--base`. Add `--protect-configs` for wider rubric/config/workflow/gate paths (defaults include root configs, both lockfiles, `.gitignore`, `.npmrc`, `.pnpmfile.cjs`, `scripts/check.ts`, `scripts/check.sh`, `.github`, declared workspace members' `package.json`/`tsconfig.json`/`package-lock.json`, all `extra_allowed_tool_configs`, and `[ts].extra_protected_paths`).
  * Protected paths include `.gitignore` files in directories with tracked descendants in either tree, trusted local tsconfig `extends` chains and ancestors of protected files. Extensionless inheritance protects each candidate file without sweeping unrelated directory contents. Add gate helpers by name or a directory such as `extra_protected_paths = ["scripts/"]`. Both protected lists extend the minimum protected set. Tool allowlist entries are exact, case-sensitive file names. Protected directories match whole path segments. Use repository-relative paths without traversal or globs. Explicit file entries must exist in the selected policy tree.
  * Workspace patterns support literal segments and `*` matching one directory per segment, including `packages/*/*`. Negation patterns and unsupported wildcard forms fail configuration. Doctor can locate the enclosing npm workspace from a member.
  * Differential checks block changed JS, TS and Svelte code outside the trusted source and test roots. Exact tool configs allowed by the selected policy are already protected and are omitted from unscanned code in both `check` and `doctor`. Add other roots in a reviewed policy change. New directories never acquire test status from their names alone.
  * Explicit `exclude_paths` apply to discovery in both trees, with or without Git. Outside Git, dependency and build directories are skipped by default. Inside Git, visibility checks always descend into directories with tracked files. A directory with no tracked files can be skipped when a trusted ignore rule matches it, it ignores itself, or its name is `node_modules`, `venv`, `.venv`, `.hg`, `.stryker-tmp` or `coverage`. A single NUL-delimited `git check-ignore -v` query identifies matching rule sources for the scan. The protected diff, shadow checks and code discovery share this decision. Embedded Git repositories, including bare repositories in ignored output, still block. The embedded repository check skips excluded `node_modules` trees. Symlinked policies, waivers, tool configs and locks are refused.
  * Workspace test discovery & visibility: auto-discovers root and per-workspace `tests/`, `test/`, and `__tests__/` directories (from the base or the approved head in differential checks) and classifies co-located `*.test.*`/`*.spec.*` files as tests; `doctor` reports both unsupported UI extensions (`.svelte`, `.vue`, `.astro`, with optional `fail_on_unsupported_extensions = true`) and first-party JS/TS files outside `source_roots`/`test_roots` (`unscannedCodeFiles`).
* **The sole sanctioned outlet (`src/_shims/`):**
  * Exact canonical `shim_paths` prefix; barrel `index.ts` restricted to pure local `export` re-exports only (no external package re-export laundering); capped by `max_shim_files`.
  * Every shim module requires a leading JSDoc with `SHIM(<pkg>): <concrete reason>` and `Remove when: <pkg> >= <semver>` (where `<pkg>` matches `SHIM(<pkg>)`) OR `Remove when: review-by: YYYY-MM-DD`.
  * **Importer-scoped lockfile resolution (`pnpm-lock.yaml` v9 & `package-lock.json` v2/v3):** resolve the shim's owning workspace importer's direct/installed dependency version (stripping peer suffixes like `1.2.3(react@19.3.1)`), reject `workspace:`/`link:`/`file:`/unresolvable/ambiguous targets and unsupported lockfiles (`yarn.lock`, `bun.lock`), and evaluate retirement against **each revision's own locks**. With two supported root locks, a trigger met by either one retires the shim even if the other lock is authoritative. Unresolved versions fail closed. Weakening or removing a surviving shim’s retirement trigger requires owner approval even after a rename. Deleting the shim or tightening its trigger in place is allowed. Any deletion alongside a new or edited surviving shim requires review, even if its package tag and body changed and Git detected no rename. The pnpm parser validates every version 9.0 YAML document. It accepts package manager and config dependency preambles and resolves versions from the final workspace document.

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
| `slop-guard.toml`, `waivers.toml`, `pnpm-workspace.yaml`, `pnpm-lock.yaml`, `package-lock.json`, `.npmrc`, workspace `package.json`/`tsconfig*.json`, `.oxlintrc.json`, `.oxfmtrc.json`, `vitest.config.*`, `stryker.config.*`, `knip.json`, `scripts/check.*`, `.github/**` | `.github/CODEOWNERS` + branch protection + isolated static check `--base <base-sha>` + `--protect-configs` | An owner reviews the listed changes and commits `slop-guard.approval` with them |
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
* Without `--base`, scan the working tree under its local policy and ignore approval records. `--protect-configs` requires `--base`. Repeating `--base` is a usage error. A target without its own policy below an enclosing policy or workspace fails with exit 2 and identifies the enclosing root.
* With `--base B`, load policy, waivers, manifests, workspace membership and inferred roots from commit B. Unapproved head manifests and compiler mappings can only add denials. Compare code debt against the merge base. A missing base `[ts]` table uses defaults and is reported even on success.

### Rule 7a. Checking protected changes

The checked directory may be a symbolic link inside or outside the repository as long as it resolves to a directory in a repository for a Git-based check or approval. Resolve it to its real path before determining the repository root and the Git prefix. Paths that escape the repository remain forbidden. Both `check --base B` and `approve` use the same path names and manifest entries described below.

1. Compute the ordinary protected changes **N** under the policy at B. Adding, editing or removing `slop-guard.toml` or `waivers.toml` requires approval, including first adoption. So does weakening or removing a surviving shim’s retirement trigger. `--protect-configs` extends N to the wider protected set.
2. Look for `slop-guard.approval` only at the checked root in the working tree. With a well-formed `[ts]` table, try to compute the full protected diff **W** even when N is empty. Approve only if W is nonempty, the digest and complete sorted path list match the record, and every path from N is in W. A path missing from W makes the comparison fail even if the record matches W exactly. W also includes changes protected only under the head policy, such as a new member’s `package.json` under an existing workspace pattern.
3. Compute W silently during `check`. Suppress parser warnings during this computation and capture Git diagnostics, discarding them unless approval succeeds. Keep the usual warning behavior for all other parsing and Git invocations, including ordinary scans and explicit `approve`. If any step from loading the head policy through computing and comparing W fails, the record grants no approval. Return exactly the output and exit status of the run without a record, even when N is nonempty. In that case N still blocks and the failed computation adds no finding on the record. This includes invalid head JSONC, a `tsconfig` that extends outside the checked root and control characters found only in W. Treat parser exhaustion, including excessive nesting, and paths containing an embedded NUL as malformed input. In the head policy these failures prevent a match. Errors in the ordinary check, including computing N, still surface. Explicit `approve` reports errors computing W and exits 2.
4. Without approval, keep the base policy. When N is empty, ignore a missing, malformed or stale record without a finding. When N is nonempty, every finding in N blocks and explains how to obtain owner approval. First adoption gets dedicated guidance. A missing file or missing `[ts]` table adds nothing. An unreadable file or malformed table adds one blocking `protected-config-modified` finding on the record. If W was computed successfully but the record does not match it, add one such finding explaining that the record may be left over from an earlier change or predate a later edit. Tell the owner to review the listed paths, replace the record at a terminal and commit it. Never print a replacement digest.

For both `approve` and record verification, compute W with `--protect-configs` semantics and the union of base and head protections. Include every path in N, weakened shim triggers, newly protected files and both trees’ local `tsconfig` inheritance chains. Use the same file visibility as an unapproved run. An edited `.gitignore` cannot hide an untracked protected directory or a moved shim from W. Trust approved ignore rules for scanning only after a match.

A match suppresses the protected findings and applies the head policy to both scans. When neither policy sets explicit source roots, combine head-inferred source roots with the base-inferred source roots that still contain a visible file. Emptying a directory or replacing it with a regular file removes that inferred root. Removing a workspace member under approval does not create a `missing-src-tree` finding for its deleted inferred root. Existing debt may be grandfathered. Base comparisons, waivers, version checks, JUnit, mutation and other blocking rules still apply.

Report the record, all approved paths and the effective policy on stderr. JSON retains `policy_source` (`worktree`, `base` or `head`), `policy_sha` (commit B or null for local and approved head policy), `base_policy_missing` and `config_changes_allowed` (all approved paths in UTF-8 byte order, otherwise empty).

### Changes to inferred roots

Compare source and test roots separately, considering only kinds that the head policy leaves to inference. An explicit `source_roots` or `test_roots` setting binds that kind through the head policy file, so omit it on both sides of the comparison. For W, infer the head’s roots from files using the same rules as for the base tree. Count tracked files present in the working tree and untracked files that Git does not ignore, subject to the visibility rules for W. This applies to workspace members as well as top-level roots. A new directory that is empty or contains only ignored untracked files adds no root. A base root that loses its last visible file is a removed root even if its directory remains. Committing the approved changes and cloning the result therefore preserves the same root rows.

For this inference only, treat an indexed submodule as a single Git entry. Never use its checkout contents to infer a root. These rules for W do not filter the files an ordinary scan covers, with or without a record.

Only first adoption (no `[ts]` table at the base and one at the head) treats the base as having no roots and lists all inferred roots. When neither side has a `[ts]` table, use the roots inferred from the base tree. An unchanged repository then has an empty W and `approve` prints `No protected changes to approve.`

For each directory in either configuration, combine its considered kinds on each side into `-` (none), `source`, `test` or `source+test`. If and only if they differ, include one row `<root>/\t<base kinds>\t<head kinds>\n` in W. For example, a test root that also becomes a source root changes from `test` to `source+test` even when the set of root directories stays the same. Sort root rows alongside file rows. Use just the relative path `<root>/` with its trailing slash in the record’s `paths`, the approval disclosure and JSON `config_changes_allowed`. Files under the directory remain subject to the ordinary rules.

Root rows never add findings to N. Changed code outside the base roots still gets the usual findings until approved. W may consist entirely of roots, so an owner can approve an inferred root change without editing policy. A single record can cover both a deleted workspace member’s manifest and its removed source root. Adding, removing or changing an inferred kind after approval changes W and restores the base policy until approval is renewed.

### Protected paths and manifest

Repository-local presentation settings must not affect path selection. Every Git diff used to select paths passes `--no-relative --ignore-submodules=none`, including visibility checks and rename detection. This keeps repository-level changes visible from a subdirectory with `diff.relative=true` and includes changed submodule commits even with `ignore = all` in `.gitmodules`. Pass `-O/dev/null` (using the platform null device) to selection diffs so a present or missing `diff.orderFile` cannot reorder paths or stop selection. Use a fixed rename limit of 1,000 for inexact matches.

Use forward slashes and name each path relative to the checked root in findings, disclosures, the record and the manifest. For a check of `sub/`, `../package.json` names the repository manifest and `package.json` names the member manifest. Sort these exact strings by UTF-8 bytes. ASCII controls (U+0000 through U+001F or U+007F) in N make `check` name the path and exit 2. In W they make `approve` do the same. A control character in a path in W alone prevents approval during `check` without causing exit 2 or adding a finding on the record. Spaces, quotes, backslashes and non-ASCII characters are allowed.

For each candidate file, compare the complete base and head entries. Each is `<mode>:<id>` or `-` for no entry. Drop equal pairs from both N and W, including differences removed by repository-local clean filters or line-ending conversion when the mode stays the same. A mode-only change counts, as does replacing a file with a symbolic link whose text equals the old contents. Undoing the sole mode change against an unchanged base leaves no protected change. The check ignores the stale record and passes under the base policy if there are no other violations.

Read the exact base entry with `git ls-tree` at B. Use the Git mode and blob ID for a regular file (`100644` or `100755`) or symbolic link (`120000`), and the mode and commit ID for a submodule (`160000`). A tree directory or missing path gives `-`.

Resolve the head entry in this order, starting at the repository root.

1. If any proper ancestor is a symbolic link on disk or a submodule in the index, use `-`. Never enumerate, read or hash descendants through such an ancestor for the manifest, even when a base directory became a populated submodule.
2. Inspect the path on disk without following links. For a symbolic link use `120000` and hash the link text as raw bytes from the operating system, without normalization. For a regular file use the working-tree blob ID from `git hash-object -- <path>`, which applies repository attributes and local configuration such as `core.autocrlf`. These contents take precedence over any staged object and any former submodule at this path.
3. Use mode `100755` for a regular file with its owner-executable bit set and `100644` otherwise. When the repository sets `core.fileMode=false`, take only the executable bit from a regular-file index entry (`100644` or `100755`). Use `100644` if the index entry is a symbolic link, a submodule or absent.
4. For an absent path, directory or other file type, consult `git ls-files --stage` at that exact path. Any unresolved stage there, regardless of mode, is an operational error naming the path (exit 2). Resolve the merge before judging the change. Use `160000:<commit id>` for a stage-0 submodule entry and `-` otherwise. A change of the recorded submodule commit changes the digest.

An unresolved index entry (a nonzero stage) is an operational error only when that entry is needed. Ignore unmerged stages at a working-tree symbolic link, and at a working-tree regular file unless `core.fileMode=false` requires its indexed mode. Unrelated conflicts have no effect. Errors confined to record verification follow Rule 7a.

Each manifest row is `<path> TAB <base entry> TAB <head entry> LF`. Concatenate W’s rows in UTF-8 byte order by path. Hash the UTF-8 bytes with SHA-256 and prefix the lowercase hexadecimal result with `sha256:`. The containing repository’s commit IDs are excluded. Rebasing, squashing or editing unrelated files preserves approval when the protected changes stay identical. Reverting even one of several protected changes invalidates the record.

The shared test vector produces `sha256:f7caa699a16ea44ea34bb7006c89248db3e0ac266a06c495b1bcd1a17cbe43b7`.

| Path | Base entry | Head entry |
|---|---|---|
| `a.toml` | `-` | `100644:3b18e512dba79e4c8300dd08aeb37f8e728b8dad` |
| `dir/b.json` | `100644:95d09f2b10159347eece71399a7e2e907ea3df4f` | `100755:e69de29bb2d1d6434b8b29ae775ad8c2e48c5391` |
| `z.lock` | `120000:257cc5642cb1a054f08cc83f2d943e56fd3ebe99` | `-` |

### Recording Owner Approval

An owner reviews the listed paths, runs `slop-guard-ts approve [path] --base <ref>` at a terminal and commits `slop-guard.approval` with the changes. This record is a visible, content-bound check. It offers no protection against deliberate forgery. Keep independent owner review and branch protection.

1. Require exactly one base. If W is empty, print `No protected changes to approve.` and exit 0 without touching the record.
2. List all rows in UTF-8 byte order by path. Label files as added, modified (including mode-only changes) or deleted. When the base kinds are `-`, show `new root  <root>/ (<head kinds>)`. When the head kinds are `-`, show `removed root  <root>/ (<base kinds>)`. Otherwise show `changed root  <root>/ (<base kinds> -> <head kinds>)`. Count each root row once in the prompt. If there are file rows, print `Review with: git --literal-pathspecs -C <checked root> diff --no-relative --ignore-submodules=none <base> -- <paths…>` with file paths only, in the same order, shell-quoting each argument as needed. Use literal names including `../` paths, leading colons, wildcards, brackets and backslashes, without per-path `:(literal)` prefixes. Follow the command with `Read any untracked files directly. Git diff omits them.` When W contains only roots, omit both lines.
3. Require both standard input and standard output to be terminals. Otherwise explain that a person must record approval at a terminal and exit 2 without writing. No option or environment variable bypasses this requirement.
4. Prompt with `Type "approve" to record approval of these N path(s):`. Only the exact trimmed reply `approve` writes the record, prints its path, reminds the owner to commit it and exits 0. Any other reply prints `Not approved.` and exits 1 without writing.

Both `check --help` and `approve --help` explain what the record approves and who must run `approve` at a terminal.

### Record format and writes

Read the file as bytes and decode strictly as UTF-8 without newline translation before parsing TOML. A leading UTF-8 byte order mark, bare carriage returns as line endings or nesting that exhausts the parser make the record malformed. A NUL in a recorded path also makes the table malformed. Only `python` and `ts` are allowed at the top level. Validate `[ts]` when checking and `[python]` before preserving it on write. Each table must have exactly two keys.

* `digest` is a string containing `sha256:` followed by exactly 64 lowercase hexadecimal digits.
* `paths` is an array of strings in strictly ascending UTF-8 byte order. Duplicates and ASCII controls are invalid.

The writer replaces `[ts]` and renders any valid `[python]` table from its parsed values. Write the shared header, then `[python]` if present, then `[ts]`, with one blank line between sections and one final newline. Each table puts `digest` before `paths`, with each JSON-quoted path on its own line indented four spaces and followed by a comma. Changing or deleting the record itself requires no approval. Exclude it from the protected diff, digest, shadow configuration checks and unscanned code. Only `slop-guard.approval` directly in the checked root has this exemption. A file with that name anywhere else, including above a checked member, is an ordinary file and participates in N and W when protected.

Refuse to write with exit 2 if the destination exists as a symbolic link, directory or other non-regular file, the file cannot be parsed, a top-level key is unknown or the other engine’s table is malformed. Write the complete record to a temporary file in the same directory. Set permissions to `0644` for a new record or preserve the existing record’s permission bits on replacement, regardless of the umask or temporary file mode. Flush the file and atomically rename it over `slop-guard.approval`. On failure remove the temporary file, keep any previous record intact and exit 2.

Regression tests exercise the real CLI with stdin, stdout and both redirected, duplicate and unsorted paths, non-regular destinations, failed writes, submodule revisions, exact link bytes and same-named files at the checked and repository roots.

### CLI and Automation

* Commands include `init`, `check`, `approve`, `explain` and `doctor`. Check supports `--json`, `--base`, `--junit`, `--min-tests`, `--stryker-report`, `--stryker-min-score` and `--protect-configs`. Init supports `--dry-run`, `--github` and `--react`.
* Version 0.3.0 removes `--allow-config-changes` and the `allow-config-changes` action input. The old flag exits 2 with instructions for `slop-guard-ts approve --base <ref>`. The workflow from `init --github` passes `--protect-configs` only on pull requests and omits the base on branch creation. Pushes grant no automatic approval. Generated workflows and adoption commands use the existing pinned action commit.
* Exit codes are 0 for success, 1 for violations or declined approval, and 2 for CLI, configuration or Git errors.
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

* Sparse checkouts that omit protected files from the working tree are unsupported. The missing files appear deleted even in a clean checkout.
* A record approves a transition between contents and modes. It has no time limit. If an approved change is reverted without removing its record, making the same change again matches that old record.
* The engine trusts repository-local clean filters and line-ending settings. A filter configured solely in a checkout’s `.git/config` can make the policy content on disk differ from the content Git hashes. Records do not guard against this deliberate local tampering. A fresh checkout is unaffected.
* The engine runs Git without global or system configuration. Filters and line-ending conversion configured only there are unavailable. A checkout made with those settings can produce a different digest from the one recorded.
* A protected Git blob larger than 64 MiB can exceed the fallback reader’s buffer and end the scan with exit 2.
* Static analysis of dynamic imports in bootstrap code can miss targets assigned through a reassigned or initially uninitialized `let`, or through `var`.
* Destructuring a rest parameter, as in `test("x", (...[t]) => t.skip())`, can evade static skip detection. The JUnit gate still rejects the reported skip.
* Working-tree paths are decoded as UTF-8. Names containing invalid byte sequences can be missed on disk.

## Verification Cadence

| Tier | Trigger | Checks |
| :--- | :--- | :--- |
| **1. Fast Inner Loop** | Every edit / pre-commit | `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `tsc` (server/ui/tests), `slop-guard-ts check .`, `vitest run tests/unit` |
| **2. PR Merge Gate** | Every PR | **Job 1 (Trusted Static, `ts/action.yml`):** `slop-guard-ts check --base <sha> --protect-configs`. **Job 2 (Project Execution):** `pnpm install --frozen-lockfile`, `tsc` + `--listFilesOnly` coverage, `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `knip`, optional `dependency-cruiser` (gated on `modulesCruised > 0` + canary), strict React Compiler verification build (`panicThreshold: "all_errors"`), `rumdl`, `vitest run --coverage --reporter=junit`, `slop-guard-ts check --junit`, live verification (`scripts/verify-live.ts` — HTTP/CAS/restart/OTLP/Playwright+CDP+axe/bundle-budget/tmux), `pnpm audit --audit-level=high`, `hadolint` |
| **3. Heavy / Nightly Gate** | Nightly / critical paths | Tier 2 + ratcheted **Stryker 10** domain mutation gate (`slop-guard-ts check --stryker-report`) + optional V8 CPU profile + opt-in TLA+ `--formal` gate |
