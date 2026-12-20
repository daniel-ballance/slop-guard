import fs from "node:fs";
import path from "node:path";
import { isatty } from "node:tty";
import { APPROVAL_FILE, approvalFor, writeApproval } from "./approval-record.ts";
import { DIFF_PATH_FLAGS } from "./git.ts";
import { changesToApprove } from "./config-selection.ts";
import { approvalNotes } from "./verification-proposal.ts";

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

function rootChange(file: string, base: string, head: string) {
  if (base === "-") return `new root  ${file} (${head})`;
  if (head === "-") return `removed root  ${file} (${base})`;
  return `changed root  ${file} (${base} -> ${head})`;
}

function showReview(root: string, ref: string, rows: ReturnType<typeof changesToApprove>) {
  const paths: string[] = [];
  for (const { path: file, base, head } of rows) {
    if (file.endsWith("/")) {
      console.log(rootChange(file, base, head));
      continue;
    }
    const change = base === "-" ? "added" : head === "-" ? "deleted" : "modified";
    console.log(`${change}  ${file}`);
    paths.push(quote(file));
  }
  if (!paths.length) return;
  console.log(
    [
      "Review with: git --literal-pathspecs -C",
      quote(root),
      "diff",
      ...DIFF_PATH_FLAGS,
      quote(ref),
      "--",
      ...paths,
    ].join(" "),
  );
  console.log("Read any untracked files directly. Git diff omits them.");
}

export function approve(
  target: string,
  ref: string,
  terminal = isatty(0) && isatty(1),
  prompt = ask,
) {
  const root = fs.realpathSync(target);
  for (const note of approvalNotes(root, ref)) console.log(note);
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
