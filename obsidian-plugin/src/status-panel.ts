import { setIcon } from "obsidian";

import type { ActiveDocumentResolution } from "./active-note.ts";
import type { DocumentIndexStatus, DocumentState } from "./types";

export type DocStatusState =
  | { kind: "none" }
  | { kind: "loading"; documentId: string }
  | { kind: "loaded"; document: DocumentState; requestId: string }
  | {
      kind: "unavailable";
      documentId: string;
      message: string;
      isAuthOrMissing: boolean;
    };

function statusBadgeMeta(doc: DocumentState): {
  label: string;
  icon: string;
  tone: "success" | "warning" | "error" | "muted";
} {
  if (doc.query_ready) {
    return { label: "Query ready", icon: "check-circle", tone: "success" };
  }
  const map: Record<
    DocumentIndexStatus,
    { label: string; icon: string; tone: "success" | "warning" | "error" | "muted" }
  > = {
    ready: { label: "Not eligible", icon: "alert-triangle", tone: "warning" },
    pending: { label: "Pending", icon: "clock", tone: "warning" },
    stale: { label: "Stale", icon: "alert-triangle", tone: "warning" },
    failed: { label: "Failed", icon: "x-circle", tone: "error" },
    not_eligible: { label: "Not eligible", icon: "alert-triangle", tone: "muted" },
  };
  return map[doc.index_status];
}

function renderKv(parent: HTMLElement, label: string, value: string): void {
  parent.createEl("div", { cls: "opsbrain-kv-key", text: label });
  parent.createEl("div", { cls: "opsbrain-kv-val", text: value });
}

/**
 * Render the active document header, index status badge, and expandable M9.4 details panel.
 */
export function renderStatusPanel(options: {
  el: HTMLElement;
  activeResolution: ActiveDocumentResolution;
  docStatus: DocStatusState;
  statusExpanded: boolean;
  reindexActive?: boolean;
  onRefresh: (documentId: string) => void;
  onToggleDetails: () => void;
  onRequestReindex?: (documentId: string) => void;
}): void {
  const {
    el,
    activeResolution,
    docStatus,
    statusExpanded,
    reindexActive = false,
    onRefresh,
    onToggleDetails,
    onRequestReindex,
  } = options;
  el.empty();

  const header = el.createDiv({ cls: "opsbrain-header" });
  header.createEl("h3", { text: "OpsBrain" });

  if (activeResolution.kind === "ok") {
    const docId = activeResolution.documentId;
    const refreshBtn = header.createEl("button", {
      cls: "opsbrain-icon-btn",
      attr: {
        "aria-label": "Refresh document index status",
        title: "Refresh status",
      },
    });
    setIcon(refreshBtn, "refresh-cw");
    refreshBtn.addEventListener("click", () => {
      onRefresh(docId);
    });
  }

  if (activeResolution.kind === "no_active_note") {
    const box = el.createDiv({ cls: "opsbrain-status-box" });
    box.createEl("div", {
      cls: "opsbrain-label",
      text: "No active Markdown note",
    });
    box.createEl("p", {
      cls: "opsbrain-meta",
      text: "Open a Markdown note to inspect its index status and ask questions.",
    });
    return;
  }

  if (activeResolution.kind === "missing_document_id") {
    const box = el.createDiv({ cls: "opsbrain-status-box" });
    box.createEl("div", { cls: "opsbrain-label", text: "Missing document_id" });
    box.createEl("p", {
      cls: "opsbrain-meta",
      text: `Note "${activeResolution.title}" has no frontmatter document_id.`,
    });
    return;
  }

  const docRow = el.createDiv({ cls: "opsbrain-doc-summary" });
  docRow.createEl("div", {
    cls: "opsbrain-doc-id",
    text: activeResolution.documentId,
  });
  if (activeResolution.documentType) {
    docRow.createEl("span", {
      cls: "opsbrain-chip",
      text: activeResolution.documentType,
    });
  }
  if (onRequestReindex) {
    const reindexBtn = docRow.createEl("button", {
      cls: "opsbrain-link-btn opsbrain-reindex-trigger",
      text: "Reindex",
    });
    reindexBtn.disabled = reindexActive;
    reindexBtn.addEventListener("click", () => {
      onRequestReindex(activeResolution.documentId);
    });
  }

  if (docStatus.kind === "loading") {
    el.createEl("div", { cls: "opsbrain-eyebrow", text: "Index status" });
    const badge = el.createDiv({ cls: "opsbrain-badge opsbrain-badge-muted" });
    const iconEl = badge.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, "clock");
    badge.createSpan({ text: "Checking index status..." });
    return;
  }

  if (docStatus.kind === "unavailable") {
    el.createEl("div", { cls: "opsbrain-eyebrow", text: "Index status" });
    const badge = el.createDiv({ cls: "opsbrain-badge opsbrain-badge-muted" });
    const iconEl = badge.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, "alert-triangle");
    badge.createSpan({ text: docStatus.message });
    return;
  }

  if (docStatus.kind === "loaded") {
    const doc = docStatus.document;
    const meta = statusBadgeMeta(doc);

    el.createEl("div", { cls: "opsbrain-eyebrow", text: "Index status" });
    const statusBar = el.createDiv({ cls: "opsbrain-status-bar" });
    const badge = statusBar.createDiv({
      cls: `opsbrain-badge opsbrain-badge-${meta.tone}`,
    });
    const iconEl = badge.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, meta.icon);
    badge.createSpan({ text: meta.label });

    const toggleBtn = statusBar.createEl("button", {
      cls: "opsbrain-link-btn",
      text: statusExpanded ? "Hide details" : "Details",
      attr: {
        "aria-expanded": statusExpanded ? "true" : "false",
        "aria-controls": "opsbrain-doc-details",
      },
    });
    toggleBtn.addEventListener("click", onToggleDetails);

    if (statusExpanded) {
      const grid = el.createDiv({
        cls: "opsbrain-kv-grid",
        attr: { id: "opsbrain-doc-details" },
      });
      renderKv(grid, "Document status", doc.document_status);
      renderKv(grid, "Review state", doc.review_state);
      renderKv(grid, "Version", String(doc.current_version));
      renderKv(grid, "Retrieval eligible", doc.retrieval_eligible ? "Yes" : "No");
      renderKv(grid, "Index status", doc.index_status);
      renderKv(grid, "Query ready", doc.query_ready ? "Yes" : "No");
      if (doc.ineligibility_reasons.length > 0) {
        renderKv(grid, "Reasons", doc.ineligibility_reasons.join(", "));
      }
    }
  }
}
