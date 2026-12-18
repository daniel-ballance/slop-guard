/**
 * Combined rule catalog powering `slop-guard-ts explain`.
 */

import { CORE_RULE_TUPLES, type RuleTuple } from "./rule-catalog-core.ts";

export interface RuleDoc {
  readonly rule: string;
  readonly summary: string;
  readonly why: string;
  readonly fix: string;
  readonly grandfatherable: boolean;
}

const DOMAIN_AND_GATE_RULES: readonly RuleTuple[] = [
  [
    "domain-purity",
    "Domain module imported a forbidden module or used an ambient impure global.",
    "I/O, clocks, randomness, and framework coupling make domain invariants untestable.",
    "Depend only on pure modules and inject clocks, IDs, and I/O via ports.",
    true,
  ],
  [
    "layer-boundary-violation",
    "Forbidden layer import or production path into a test or unscanned module.",
    "Test names and scan boundaries cannot exempt shipped or reachable code.",
    "Move shipped code into production roots and ensure all resolved targets respect layer rules.",
    true,
  ],
  [
    "no-raw-use-effect",
    "Direct `useEffect`/`useLayoutEffect`/`useInsertionEffect` outside `hooks_paths`.",
    "Ad-hoc effects cause stale closures, fetch waterfalls, and synchronization bugs.",
    "Derive state during render, use event handlers/loaders, or isolate in `hooks_paths`.",
    true,
  ],
  [
    "hooks-budget-exceeded",
    "Number of files under `hooks_paths` exceeds configured `max_hooks_files`.",
    "Unbounded wrapper hooks launder arbitrary `useEffect` calls back into UI code.",
    "Eliminate unnecessary effects instead of creating more hook files.",
    true,
  ],
  [
    "no-dangerously-set-inner-html",
    "Raw HTML injection (`dangerouslySetInnerHTML`, `innerHTML`, `insertAdjacentHTML`).",
    "Unescaped HTML sinks introduce XSS vulnerabilities.",
    "Render structured JSX or isolate sanitized rendering in `sanitizer_paths` / shims.",
    true,
  ],
  [
    "no-jsx-inline-comment",
    "JSX inline comment detected.",
    "JSX comments bypass standard comment rules and clutter render trees.",
    "Remove the JSX comment and extract clearly named subcomponents.",
    true,
  ],
  [
    "no-array-index-key",
    "Array `.map` index binding used directly inside a React JSX `key` prop.",
    "Index keys corrupt component state when lists reorder, insert, or filter.",
    "Key list items by a stable domain identifier.",
    true,
  ],
  [
    "no-manual-memo-with-compiler",
    "Manual `useMemo`/`useCallback`/`React.memo` used when React Compiler is enabled.",
    "Manual memoization boilerplate obscures intent when the compiler memoizes automatically.",
    "Remove redundant manual memoization or isolate justified cases in `hooks_paths`.",
    true,
  ],
  [
    "no-test-detection-in-src",
    "Production code branches on `VITEST`, `NODE_TEST_CONTEXT`, `NODE_ENV === 'test'`, or imports `vitest`/`node:test`.",
    "Test-detecting production code lets tests pass without exercising real logic.",
    "Inject test doubles through constructors or typed configuration.",
    true,
  ],
  [
    "shims-must-be-quarantined",
    "Shim marker or `_shims/` directory found outside canonical shim paths.",
    "Unquarantined shims bypass CODEOWNERS review and spread hacks into core code.",
    "Move the workaround into configured `shim_paths`.",
    true,
  ],
  [
    "shim-index-exports-only",
    "Shim barrel `index.ts` contains logic or external package re-exports.",
    "Each shim needs its own tagged file and must not launder arbitrary external packages.",
    "Keep `index.ts` strictly to relative `export ... from './...'` re-exports.",
    true,
  ],
  [
    "shim-missing-tag",
    "Shim module JSDoc lacks `SHIM(<package>): <reason>`.",
    "Untagged shims cannot be audited or traced to an upstream issue.",
    "Document `SHIM(<package>): <concrete limitation>` in the leading JSDoc block.",
    true,
  ],
  [
    "shim-invalid-reason",
    "Shim reason is a placeholder (`TBD`, `later`, `???`, etc.).",
    "Placeholder excuses prevent reviewers from verifying necessity.",
    "Describe the concrete upstream bug or missing feature.",
    true,
  ],
  [
    "shim-missing-remove-when",
    "Shim lacks a machine-verifiable `Remove when:` condition.",
    "Unverifiable prose shims remain in the codebase forever.",
    "Specify `Remove when: <pkg> >= <semver>` or `Remove when: review-by: YYYY-MM-DD`.",
    true,
  ],
  [
    "shim-package-mismatch",
    "Package in `Remove when:` does not match `SHIM(<pkg>):`.",
    "Mismatched package names allow a shim to anchor on an unrelated dependency.",
    "Reference the same package name in both `SHIM(<pkg>):` and `Remove when:`.",
    true,
  ],
  [
    "shim-unknown-package",
    "Shim package could not be unambiguously resolved from the workspace lockfile.",
    "Unresolved, workspace/link, or missing lockfile packages disable retirement checks.",
    "Match the owning importer's exact dependency name or use `review-by: YYYY-MM-DD`.",
    false,
  ],
  [
    "shim-retirement-due",
    "Shim reached its lockfile semver threshold or review-by deadline.",
    "Once the upstream fix lands, dead shims must be deleted rather than left to rot.",
    "Verify upstream behavior and delete the shim, or renew with documented evidence.",
    false,
  ],
  [
    "shim-budget-exceeded",
    "Number of shim modules exceeds configured `max_shim_files`.",
    "Unbounded shims turn the quarantine into a second codebase.",
    "Retire an existing shim before adding another.",
    true,
  ],
  [
    "no-unapproved-test-skip",
    "Unapproved skip, focus, todo, fails, or empty `.each([])` found in tests.",
    "Agents can silence failing tests instead of fixing the underlying defect.",
    "Fix the failing test or record a dated waiver in `waivers.toml` scoped to this rule and path. Static waivers do not excuse skipped tests in the separate JUnit XML gate.",
    true,
  ],
  [
    "no-source-scraping-tests",
    "Behavioral test reads production source files from disk.",
    "Source-scraping tests assert syntax rather than observable runtime behavior.",
    "Assert runtime behavior through public APIs.",
    true,
  ],
  [
    "waiver-expired",
    "An entry in `waivers.toml` has passed its expiry date.",
    "Temporary waivers must expire so exceptions never become permanent.",
    "Resolve the waived violation and remove the expired entry.",
    false,
  ],
  [
    "engine-version-mismatch",
    "Active slop-guard-ts version does not satisfy policy `required_version`.",
    "Prevents silent downgrades of the guardrail engine in CI or local workflows.",
    "Upgrade slop-guard-ts to satisfy `required_version` in slop-guard.toml.",
    false,
  ],
  [
    "junit-gate-failed",
    "JUnit XML test report failed structural zero-skip or minimum-test-count gate.",
    "Checks the reported cases and outcomes. CI must independently verify the runner exit and expected suite inventory.",
    "Fix skipped/failing tests or verify JUnit XML generation.",
    false,
  ],
  [
    "conformance-gate-failed",
    "Model conformance evidence is incomplete, stale or inconsistent.",
    "Covered code, model steps, generated sequences and negative fixtures must agree.",
    "Reconcile the protected manifest and rerun the conformance harness.",
    false,
  ],
  [
    "stryker-gate-failed",
    "Stryker mutation report failed score, coverage, or integrity gate.",
    "Ensures pure domain logic tests actually catch behavioral mutations.",
    "Strengthen domain tests to kill survived/uncovered mutants and resolve errors.",
    false,
  ],
];

export const RULE_CATALOG: Readonly<Record<string, RuleDoc>> = Object.fromEntries(
  [...CORE_RULE_TUPLES, ...DOMAIN_AND_GATE_RULES].map(
    ([rule, summary, why, fix, grandfatherable]) => [
      rule,
      { rule, summary, why, fix, grandfatherable },
    ],
  ),
);
