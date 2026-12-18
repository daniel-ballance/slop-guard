import fs from "node:fs";
import path from "node:path";
import { isatty } from "node:tty";
import { APPROVAL_FILE, approvalFor, writeApproval } from "./approval-record.ts";
import { changesToApprove } from "./config-selection.ts";

function ask(prompt: string) {
  process.stdout.write(prompt);
  const byte = Buffer.alloc(1);
  const reply: number[] = [];
  while (fs.readSync(0, byte) && byte[0] !== 10) reply.push(byte.readUInt8());
  return Buffer.from(reply).toString();
}

function quote(arg: string) {
  return /^[a-zA-Z0-9@._/+-]+$/.test(arg) ? arg : "'" + arg.replaceAll("'", "'\\''") + "'";
}

function showReview(root: string, ref: string, rows: ReturnType<typeof changesToApprove>) {
  for (const row of rows) {
    const change = row.base === "-" ? "added" : row.head === "-" ? "deleted" : "modified";
    console.log(`${change}  ${row.path}`);
  }
  const dir = path.relative(process.cwd(), root);
  const git = dir ? "git -C " + quote(dir) : "git";
  const paths = rows.map((row) => quote(row.path)).join(" ");
  console.log(`Review with: ${git} diff ${quote(ref)} -- ${paths}`);
  if (rows.some((row) => row.base === "-"))
    console.log("Read any untracked files directly. Git diff omits them.");
}

export function approve(
  target: string,
  ref: string,
  terminal = isatty(0) && isatty(1),
  prompt = ask,
) {
  const root = fs.realpathSync(target);
  const rows = changesToApprove(root, ref);
  if (!rows.length) {
    console.log("No protected changes to approve.");
    return 0;
  }
  const record = approvalFor(rows);
  showReview(root, ref, rows);
  if (!terminal) {
    console.error("Approval must be recorded by a person at a terminal.");
    return 2;
  }
  const reply = prompt(
    `Type "approve" to record approval of these ${String(rows.length)} path(s): `,
  );
  if (reply.trim() !== "approve") {
    console.log("Not approved.");
    return 1;
  }
  try {
    writeApproval(root, record);
  } catch (error) {
    console.error(
      `Cannot write ${APPROVAL_FILE}: ${error instanceof Error ? error.message : String(error)}`,
    );
    return 2;
  }
  console.log(
    `Wrote ${path.join(root, APPROVAL_FILE)}. Commit ${APPROVAL_FILE} with the reviewed changes.`,
  );
  return 0;
}
