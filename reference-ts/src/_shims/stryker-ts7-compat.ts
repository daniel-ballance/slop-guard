/**
 * Quarantined compatibility metadata for TypeScript 7.0.x toolchain extensions.
 *
 * SHIM(@stryker-mutator/core): Stryker 10.1.1 calls legacy ts.parseConfigFileTextToJson absent in TS 7.0.x; pnpm-workspace.yaml pins typescript 6.0.3 privately for Stryker.
 * Remove when: @stryker-mutator/core >= 11.0.0
 */

export const STRYKER_TS7_SHIM_ACTIVE = true;
