export type ParsedSourceUri =
  | { ok: true; vault: string; relativePath: string }
  | { ok: false; kind: "invalid_uri" | "path_traversal"; reason: string };

export type SourceTargetResolution =
  | { ok: true; vault: string; relativePath: string }
  | {
      ok: false;
      kind: "invalid_uri" | "path_traversal" | "wrong_vault";
      reason: string;
    };

/**
 * Parse and validate an obsidian://<vault>/<relative-path>.md URI.
 */
export function parseSourceUri(rawUri: string): ParsedSourceUri {
  const trimmed = rawUri.trim();
  if (trimmed.length === 0) {
    return { ok: false, kind: "invalid_uri", reason: "Source URI is empty." };
  }

  if (!trimmed.startsWith("obsidian://")) {
    return {
      ok: false,
      kind: "invalid_uri",
      reason: "Unsupported source URI scheme; expected obsidian://.",
    };
  }

  const remainder = trimmed.slice("obsidian://".length);
  const slashIndex = remainder.indexOf("/");
  if (slashIndex <= 0 || slashIndex === remainder.length - 1) {
    return {
      ok: false,
      kind: "invalid_uri",
      reason: "Source URI must include both vault name and relative path.",
    };
  }

  const vault = remainder.slice(0, slashIndex).trim();
  const rawPath = remainder.slice(slashIndex + 1);

  if (vault.length === 0) {
    return {
      ok: false,
      kind: "invalid_uri",
      reason: "Source URI vault name is empty.",
    };
  }

  if (
    rawPath.includes("\\") ||
    rawPath.includes("\0") ||
    /%2e%2e/i.test(rawPath)
  ) {
    return {
      ok: false,
      kind: "path_traversal",
      reason: "Source URI contains disallowed path characters.",
    };
  }

  const segments = rawPath.split("/").filter((s) => s.length > 0);
  if (
    segments.length === 0 ||
    segments.some((seg) => seg === "." || seg === "..")
  ) {
    return {
      ok: false,
      kind: "path_traversal",
      reason: "Source URI contains invalid path traversal segments.",
    };
  }

  const relativePath = segments.join("/");
  if (!relativePath.endsWith(".md")) {
    return {
      ok: false,
      kind: "invalid_uri",
      reason: "Source URI must point to a Markdown (.md) note.",
    };
  }

  return { ok: true, vault, relativePath };
}

/**
 * Resolve a source_uri against the currently open Obsidian vault name.
 */
export function resolveSourceNoteTarget(
  rawUri: string,
  currentVaultName: string,
): SourceTargetResolution {
  const parsed = parseSourceUri(rawUri);
  if (!parsed.ok) {
    return parsed;
  }

  const expectedVault = currentVaultName.trim();
  if (expectedVault.length > 0 && parsed.vault !== expectedVault) {
    return {
      ok: false,
      kind: "wrong_vault",
      reason: `Source belongs to vault "${parsed.vault}", but current vault is "${expectedVault}".`,
    };
  }

  return parsed;
}

/**
 * Verify that the target file's frontmatter document_id matches the expected citation document_id.
 */
export function verifySourceDocumentId(
  expectedDocumentId: string,
  frontmatter: Record<string, unknown> | null | undefined,
): { ok: true } | { ok: false; reason: string } {
  const actual =
    typeof frontmatter?.document_id === "string"
      ? frontmatter.document_id.trim()
      : "";
  if (actual.length === 0) {
    return {
      ok: false,
      reason: "Target note is missing frontmatter document_id.",
    };
  }
  if (actual !== expectedDocumentId.trim()) {
    return {
      ok: false,
      reason: `Target note document_id ("${actual}") does not match expected "${expectedDocumentId}".`,
    };
  }
  return { ok: true };
}

/**
 * Find the 0-based line number in Markdown content matching a retrieved excerpt.
 */
export function findExcerptLineNumber(
  content: string,
  excerpt: string,
): number | null {
  const normalizedExcerpt = excerpt.replace(/\r\n/g, "\n").trim();
  if (normalizedExcerpt.length === 0) {
    return null;
  }

  const normalizedContent = content.replace(/\r\n/g, "\n");
  const exactIdx = normalizedContent.indexOf(normalizedExcerpt);
  if (exactIdx !== -1) {
    return normalizedContent.slice(0, exactIdx).split("\n").length - 1;
  }

  const contentLines = normalizedContent.split("\n");
  const excerptLines = normalizedExcerpt
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length >= 12);

  for (const candidate of excerptLines) {
    const lineIdx = contentLines.findIndex((line) => line.includes(candidate));
    if (lineIdx !== -1) {
      return lineIdx;
    }
  }

  const prefix = normalizedExcerpt.slice(0, 60).trim();
  if (prefix.length >= 12) {
    const lineIdx = contentLines.findIndex((line) => line.includes(prefix));
    if (lineIdx !== -1) {
      return lineIdx;
    }
  }

  return null;
}
