import fs from "node:fs";
import path from "node:path";

export function replaceFile(file: string, text: string): void {
  const tmp = fs.mkdtempSync(path.join(path.dirname(file), ".slop-guard-"));
  const replacement = path.join(tmp, "replacement");
  try {
    fs.writeFileSync(replacement, text, { flag: "wx", mode: fs.lstatSync(file).mode });
    fs.renameSync(replacement, file);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}
