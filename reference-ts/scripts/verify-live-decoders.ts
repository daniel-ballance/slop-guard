/**
 * Zero-dependency OTLP protobuf wire decoder, ZIP archive canary scanner, and feature-map parser for live verification.
 */

import fs from "node:fs";
import zlib from "node:zlib";

interface ProtoField {
  readonly fieldNumber: number;
  readonly wireType: number;
  readonly bytes: Buffer;
}

export interface DecodedOtlpSummary {
  readonly spanCount: number;
  readonly spanNames: readonly string[];
  readonly strings: readonly string[];
}

function readVarint(
  buf: Buffer,
  offset: number,
): { readonly value: number; readonly next: number } {
  let value = 0;
  let shift = 0;
  let pos = offset;
  while (pos < buf.length) {
    const byte = buf[pos] ?? 0;
    pos += 1;
    value += (byte & 0x7f) * 2 ** shift;
    if ((byte & 0x80) === 0) {
      return { value, next: pos };
    }
    shift += 7;
    if (shift > 56) {
      throw new Error("Malformed protobuf varint (>64 bits).");
    }
  }
  throw new Error("Truncated protobuf varint.");
}

function readProtoFields(buf: Buffer): readonly ProtoField[] {
  const fields: ProtoField[] = [];
  let pos = 0;
  while (pos < buf.length) {
    const tag = readVarint(buf, pos);
    pos = tag.next;
    const fieldNumber = Math.floor(tag.value / 8);
    const wireType = tag.value & 7;
    if (wireType === 0) {
      const v = readVarint(buf, pos);
      pos = v.next;
    } else if (wireType === 1) {
      pos += 8;
    } else if (wireType === 5) {
      pos += 4;
    } else if (wireType === 2) {
      const len = readVarint(buf, pos);
      pos = len.next;
      const end = pos + len.value;
      if (end > buf.length) {
        throw new Error("Truncated length-delimited protobuf field.");
      }
      fields.push({ fieldNumber, wireType, bytes: buf.subarray(pos, end) });
      pos = end;
    } else {
      throw new Error(`Unsupported protobuf wire type: ${String(wireType)}`);
    }
  }
  return fields;
}

function decodeAnyValue(buf: Buffer, strings: string[]): void {
  for (const field of readProtoFields(buf)) {
    if (field.fieldNumber === 1) {
      strings.push(field.bytes.toString("utf8"));
    } else if (field.fieldNumber === 5) {
      for (const el of readProtoFields(field.bytes)) {
        if (el.fieldNumber === 1) {
          decodeAnyValue(el.bytes, strings);
        }
      }
    } else if (field.fieldNumber === 6) {
      for (const kv of readProtoFields(field.bytes)) {
        if (kv.fieldNumber === 1) {
          decodeKeyValue(kv.bytes, strings);
        }
      }
    }
  }
}

function decodeKeyValue(buf: Buffer, strings: string[]): void {
  for (const field of readProtoFields(buf)) {
    if (field.fieldNumber === 1) {
      strings.push(field.bytes.toString("utf8"));
    } else if (field.fieldNumber === 2) {
      decodeAnyValue(field.bytes, strings);
    }
  }
}

function decodeSpan(buf: Buffer, spanNames: string[], strings: string[]): void {
  for (const field of readProtoFields(buf)) {
    if (field.fieldNumber === 5) {
      const name = field.bytes.toString("utf8");
      spanNames.push(name);
      strings.push(name);
    } else if (field.fieldNumber === 9) {
      decodeKeyValue(field.bytes, strings);
    } else if (field.fieldNumber === 11) {
      for (const evField of readProtoFields(field.bytes)) {
        if (evField.fieldNumber === 2) {
          strings.push(evField.bytes.toString("utf8"));
        } else if (evField.fieldNumber === 3) {
          decodeKeyValue(evField.bytes, strings);
        }
      }
    } else if (field.fieldNumber === 13) {
      for (const lnField of readProtoFields(field.bytes)) {
        if (lnField.fieldNumber === 4) {
          decodeKeyValue(lnField.bytes, strings);
        }
      }
    } else if (field.fieldNumber === 15) {
      for (const stField of readProtoFields(field.bytes)) {
        if (stField.fieldNumber === 2) {
          strings.push(stField.bytes.toString("utf8"));
        }
      }
    }
  }
}

function decodeResourceSpans(buf: Buffer, spanNames: string[], strings: string[]): void {
  for (const field of readProtoFields(buf)) {
    if (field.fieldNumber === 1) {
      for (const rField of readProtoFields(field.bytes)) {
        if (rField.fieldNumber === 1) {
          decodeKeyValue(rField.bytes, strings);
        }
      }
    } else if (field.fieldNumber === 2) {
      for (const scopeField of readProtoFields(field.bytes)) {
        if (scopeField.fieldNumber === 2) {
          decodeSpan(scopeField.bytes, spanNames, strings);
        }
      }
    }
  }
}

/**
 * Structurally decode OTLP protobuf ExportTraceServiceRequest batches into span names and strings.
 */
export function decodeOtlpTraceBatches(payloads: readonly Buffer[]): DecodedOtlpSummary {
  const spanNames: string[] = [];
  const strings: string[] = [];
  for (const batch of payloads) {
    for (const field of readProtoFields(batch)) {
      if (field.fieldNumber === 1) {
        decodeResourceSpans(field.bytes, spanNames, strings);
      }
    }
  }
  return { spanCount: spanNames.length, spanNames, strings };
}

/**
 * Decompress every ZIP entry via the Central Directory and return any forbidden substrings found.
 */
export function scanZipForForbiddenSubstrings(
  zipPath: string,
  forbidden: readonly string[],
): readonly string[] {
  const buf = fs.readFileSync(zipPath);
  let eocdOffset = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65_557); i -= 1) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocdOffset = i;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error(`Invalid ZIP archive (missing EOCD): ${zipPath}`);
  }
  const entryCount = buf.readUInt16LE(eocdOffset + 10);
  let cdOffset = buf.readUInt32LE(eocdOffset + 16);
  const hits: string[] = [];

  for (let idx = 0; idx < entryCount; idx += 1) {
    if (buf.readUInt32LE(cdOffset) !== 0x02014b50) {
      throw new Error(`Invalid ZIP Central Directory header at offset ${String(cdOffset)}`);
    }
    const method = buf.readUInt16LE(cdOffset + 10);
    const compressedSize = buf.readUInt32LE(cdOffset + 20);
    const nameLen = buf.readUInt16LE(cdOffset + 28);
    const extraLen = buf.readUInt16LE(cdOffset + 30);
    const commentLen = buf.readUInt16LE(cdOffset + 32);
    const localOffset = buf.readUInt32LE(cdOffset + 42);
    const entryName = buf.subarray(cdOffset + 46, cdOffset + 46 + nameLen).toString("utf8");
    cdOffset += 46 + nameLen + extraLen + commentLen;

    const localNameLen = buf.readUInt16LE(localOffset + 26);
    const localExtraLen = buf.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + localNameLen + localExtraLen;
    const rawData = buf.subarray(dataStart, dataStart + compressedSize);
    const content =
      method === 8 ? zlib.inflateRawSync(rawData).toString("utf8") : rawData.toString("utf8");
    for (const needle of forbidden) {
      if (content.includes(needle)) {
        hits.push(`${entryName}:${needle}`);
      }
    }
  }
  return hits;
}

/**
 * Extract declared flow IDs from `verification/feature_map.yaml`.
 */
export function extractFeatureMapFlowIds(yamlPath: string): readonly string[] {
  const lines = fs.readFileSync(yamlPath, "utf8").split(/\r?\n/);
  const ids: string[] = [];
  for (const line of lines) {
    const match = /^\s*-\s+id:\s*([A-Za-z0-9_-]+)\s*$/.exec(line);
    if (match?.[1] !== undefined) {
      ids.push(match[1]);
    }
  }
  return ids;
}
