/**
 * Command-line entrypoint for refsvc-ts (`serve`, `migrate`, `version`).
 */

import { runServerForever } from "../../bootstrap/server.ts";
import { loadSettings } from "../../config/settings.ts";
import { SqliteOrderRepository } from "../../db/sqlite-order-repo.ts";

const APP_VERSION = "0.1.0";

async function main(argv: readonly string[]): Promise<number> {
  const cmd = argv[0] ?? "version";
  if (cmd === "version" || cmd === "--version") {
    console.log(`refsvc-ts ${APP_VERSION}`);
    return 0;
  }
  if (cmd === "migrate") {
    const settings = loadSettings();
    const repo = new SqliteOrderRepository(settings.dbPath, settings.migrationsDir);
    repo.close();
    console.log(`migrations applied to ${settings.dbPath}`);
    return 0;
  }
  if (cmd === "serve") {
    const settings = loadSettings();
    await runServerForever(settings);
    return 0;
  }
  console.error(`Unknown command: '${cmd}'. Expected serve, migrate, or version.`);
  return 2;
}

const code = await main(process.argv.slice(2));
if (code !== 0) {
  process.exitCode = code;
}
