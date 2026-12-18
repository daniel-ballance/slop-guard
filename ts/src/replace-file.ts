import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

export function replaceFile(file: string, text: string): void {
  const existing = fs.lstatSync(file, { throwIfNoEntry: false });
  if (existing && !existing.isFile()) throw new Error(file + " must be a regular file.");
  const replacement = path.join(path.dirname(file), ".slop-guard-" + randomUUID());
  const fd = fs.openSync(replacement, "wx", 0o600);
  try {
    try {
      fs.writeFileSync(fd, text);
      fs.fchmodSync(fd, existing ? existing.mode & 0o777 : 0o644);
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.renameSync(replacement, file);
  } catch (error) {
    fs.rmSync(replacement, { force: true });
    throw error;
  }
}
