import { api } from "../api";
import type { SkillFileSpec } from "../types";

export const MAX_SKILL_FILE_BYTES = 1_048_576; // 1 MB
export const MAX_SKILL_BUNDLE_BYTES = 5_242_880; // 5 MB
export const MAX_SKILL_FILES = 100;
export const IGNORED_SKILL_PATH_PARTS = new Set([
  ".git",
  "__pycache__",
  "node_modules",
  ".venv",
  ".pytest_cache",
]);

export function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export function decodedSkillFileBytes(sf: Pick<SkillFileSpec, "content" | "encoding">): number {
  const raw = sf.content || "";
  if (sf.encoding === "base64") {
    const clean = raw.replace(/\s+/g, "");
    if (!clean) return 0;
    const padding = clean.endsWith("==") ? 2 : clean.endsWith("=") ? 1 : 0;
    return Math.max(0, Math.floor((clean.length * 3) / 4) - padding);
  }
  return new TextEncoder().encode(raw).length;
}

export function formatByteSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function isImageSkillPath(path: string): boolean {
  const low = path.trim().toLowerCase();
  return (
    low.endsWith(".png") ||
    low.endsWith(".jpg") ||
    low.endsWith(".jpeg") ||
    low.endsWith(".gif") ||
    low.endsWith(".webp") ||
    low.endsWith(".svg")
  );
}

export function mimeTypeForSkillPath(path: string): string {
  const low = path.trim().toLowerCase();
  if (low.endsWith(".png")) return "image/png";
  if (low.endsWith(".jpg") || low.endsWith(".jpeg")) return "image/jpeg";
  if (low.endsWith(".gif")) return "image/gif";
  if (low.endsWith(".webp")) return "image/webp";
  if (low.endsWith(".svg")) return "image/svg+xml";
  if (low.endsWith(".pdf")) return "application/pdf";
  return "application/octet-stream";
}

export function shouldAutoExecutable(relPath: string): boolean {
  const clean = relPath.trim().replace(/\\/g, "/").replace(/^(?:\.\/)+/, "");
  const parts = clean.split("/");
  const low = clean.toLowerCase();
  return (
    (parts.length > 1 && parts[0].toLowerCase() === "scripts") ||
    low.endsWith(".sh") ||
    low.endsWith(".py") ||
    low.endsWith(".ps1")
  );
}

export async function readBrowserFileAsSkillSpec(
  file: File,
  relPath: string
): Promise<{ spec?: SkillFileSpec; skipReason?: string; byteSize: number }> {
  const cleanPath = relPath.trim().replace(/\\/g, "/").replace(/^(?:\.\/)+/, "");
  if (file.size > MAX_SKILL_FILE_BYTES) {
    return {
      skipReason: `Skipped '${cleanPath}' (${formatByteSize(file.size)} exceeds 1 MB cap)`,
      byteSize: file.size,
    };
  }
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let hasNul = false;
  for (let i = 0; i < bytes.length; i++) {
    if (bytes[i] === 0) {
      hasNul = true;
      break;
    }
  }
  if (!hasNul) {
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      return {
        spec: {
          path: cleanPath,
          content: text,
          encoding: "utf-8",
          executable: shouldAutoExecutable(cleanPath) ? true : undefined,
        },
        byteSize: bytes.byteLength,
      };
    } catch {
      // Non-UTF-8 falls back to base64
    }
  }
  return {
    spec: {
      path: cleanPath,
      content: arrayBufferToBase64(buf),
      encoding: "base64",
      executable: shouldAutoExecutable(cleanPath) ? true : undefined,
    },
    byteSize: bytes.byteLength,
  };
}

export async function readBrowserFolderToParsedSkill(fileList: FileList) {
  const skippedClientFiles: string[] = [];
  const rawEntries: SkillFileSpec[] = [];
  let totalBytes = 0;
  let detectedRootName: string | undefined;

  const sortedFiles = Array.from(fileList).sort((a, b) => {
    const pa = (a as File & { webkitRelativePath?: string }).webkitRelativePath || a.name;
    const pb = (b as File & { webkitRelativePath?: string }).webkitRelativePath || b.name;
    return pa.localeCompare(pb);
  });

  for (const file of sortedFiles) {
    const rawRel =
      ((file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name)
        .trim()
        .replace(/\\/g, "/")
        .replace(/^(?:\.\/)+/, "");
    if (!rawRel) continue;
    const parts = rawRel.split("/");
    if (!detectedRootName && parts.length > 1) {
      detectedRootName = parts[0];
    }
    if (parts.some((p) => IGNORED_SKILL_PATH_PARTS.has(p))) {
      continue;
    }
    if (rawEntries.length >= MAX_SKILL_FILES + 1) {
      skippedClientFiles.push(`Skipped '${rawRel}' (exceeds ${MAX_SKILL_FILES} file bundle cap)`);
      continue;
    }
    if (totalBytes + file.size > MAX_SKILL_BUNDLE_BYTES + MAX_SKILL_FILE_BYTES) {
      skippedClientFiles.push(`Skipped '${rawRel}' (would exceed 5 MB bundle cap)`);
      continue;
    }

    const { spec, skipReason, byteSize } = await readBrowserFileAsSkillSpec(file, rawRel);
    if (!spec) {
      if (skipReason) skippedClientFiles.push(skipReason);
      continue;
    }
    if (spec.path.toLowerCase().split("/").pop() !== "skill.md") {
      totalBytes += byteSize;
    }
    rawEntries.push(spec);
  }

  const parsed = await api.parseSkillUpload(rawEntries, detectedRootName);
  return {
    parsed,
    skippedFiles: [...skippedClientFiles, ...(parsed.skipped_files || [])],
  };
}

export function findMissingSkillReferences(instructions: string, files: SkillFileSpec[]): string[] {
  const body = instructions || "";
  const regex =
    /`(?:\.\/)?((?:references|scripts|assets|resources)\/[^`\s]+)`|\]\(\s*(?:\.\/)?((?:references|scripts|assets|resources)\/[^)\s#?]+)/g;
  const refs: string[] = [];
  const seen = new Set<string>();
  let match: RegExpExecArray | null;
  while ((match = regex.exec(body)) !== null) {
    const raw = (match[1] || match[2] || "").replace(/^(?:\.\/)+/, "");
    if (raw && !seen.has(raw)) {
      seen.add(raw);
      refs.push(raw);
    }
  }
  if (refs.length === 0) return [];
  const presentLower = new Set(files.map((f) => f.path.replace(/\\/g, "/").toLowerCase()));
  return refs.filter((r) => !presentLower.has(r.toLowerCase()));
}

export function skillFolderCategory(path: string): "references" | "scripts" | "assets" | "resources" | "other" {
  const first = path.trim().replace(/\\/g, "/").split("/")[0]?.toLowerCase() || "";
  if (first === "references" || first === "scripts" || first === "assets" || first === "resources") {
    return first;
  }
  return "other";
}
