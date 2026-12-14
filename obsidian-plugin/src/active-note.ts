import type { FrontMatterCache } from "obsidian";

export interface ActiveFileInfo {
  path: string;
  basename: string;
}

export type ActiveDocumentResolution =
  | { kind: "no_active_note" }
  | { kind: "missing_document_id"; filePath: string; title: string }
  | {
      kind: "ok";
      documentId: string;
      documentType: string | null;
      filePath: string;
      title: string;
    };

function readNonEmptyString(value: unknown): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

/**
 * Resolve OpsBrain document metadata from an active Markdown file and its cached frontmatter.
 */
export function resolveActiveDocument(
  activeFile: ActiveFileInfo | null,
  frontmatter: FrontMatterCache | Record<string, unknown> | null | undefined,
): ActiveDocumentResolution {
  if (!activeFile) {
    return { kind: "no_active_note" };
  }

  const documentId = readNonEmptyString(frontmatter?.document_id);
  if (!documentId) {
    return {
      kind: "missing_document_id",
      filePath: activeFile.path,
      title: activeFile.basename,
    };
  }

  const documentType = readNonEmptyString(frontmatter?.document_type);
  return {
    kind: "ok",
    documentId,
    documentType,
    filePath: activeFile.path,
    title: activeFile.basename,
  };
}
