import { Notice, setIcon, TFile } from "obsidian";
import type { App } from "obsidian";

import {
  findExcerptLineNumber,
  resolveSourceNoteTarget,
  verifySourceDocumentId,
} from "./source-note.ts";
import type { EvidenceItem, QueryResponse } from "./types";

function openFileInMainEditor(
  app: App,
  file: TFile,
  line: number | null,
): Promise<void> {
  const openState = line !== null ? { eState: { line } } : undefined;
  const recent = app.workspace.getMostRecentLeaf();
  if (recent && recent.getRoot() === app.workspace.rootSplit) {
    return recent.openFile(file, openState);
  }
  return app.workspace.getLeaf("tab").openFile(file, openState);
}

/**
 * Resolve, verify document_id, and open a cited Markdown note in the main editor pane.
 */
export async function openEvidenceSourceNote(
  app: App,
  item: EvidenceItem,
  vaultNameOverride: string,
): Promise<{ ok: true } | { ok: false; reason: string }> {
  const currentVault = vaultNameOverride.trim() || app.vault.getName();
  const target = resolveSourceNoteTarget(item.source_uri, currentVault);
  if (!target.ok) {
    new Notice(target.reason);
    return { ok: false, reason: target.reason };
  }

  const abstractFile = app.vault.getAbstractFileByPath(target.relativePath);
  if (!(abstractFile instanceof TFile)) {
    const reason = `Source unavailable: "${target.relativePath}" was not found in this vault.`;
    new Notice(reason);
    return { ok: false, reason };
  }

  const cache = app.metadataCache.getFileCache(abstractFile);
  const verified = verifySourceDocumentId(item.document_id, cache?.frontmatter);
  if (!verified.ok) {
    new Notice(verified.reason);
    return { ok: false, reason: verified.reason };
  }

  const content = await app.vault.cachedRead(abstractFile);
  const targetLine = findExcerptLineNumber(content, item.excerpt);
  await openFileInMainEditor(app, abstractFile, targetLine);
  return { ok: true };
}

/**
 * Render an answer string with clickable [cit_N] chips that scroll to and highlight the matching source card.
 */
export function renderAnswerWithCitationChips(
  answerEl: HTMLElement,
  answer: string,
  resultContainer: HTMLElement,
): void {
  const tokenRe = /\[(cit_\d+)\]/g;
  let lastIndex = 0;
  for (const match of answer.matchAll(tokenRe)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      answerEl.appendText(answer.slice(lastIndex, idx));
    }
    const citationId = match[1];
    const chip = answerEl.createEl("button", {
      cls: "opsbrain-citation-chip",
      text: `[${citationId}]`,
      attr: { "aria-label": `Jump to source ${citationId}` },
    });
    chip.addEventListener("click", () => {
      const cards = resultContainer.querySelectorAll(".opsbrain-card");
      const prefersReduced =
        typeof window !== "undefined" &&
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      for (const card of Array.from(cards)) {
        if (card.getAttribute("data-citation-id") === citationId) {
          card.scrollIntoView({
            behavior: prefersReduced ? "auto" : "smooth",
            block: "nearest",
          });
          card.addClass("opsbrain-card-highlight");
          setTimeout(() => card.removeClass("opsbrain-card-highlight"), 1200);
          break;
        }
      }
    });
    lastIndex = idx + match[0].length;
  }
  if (lastIndex < answer.length) {
    answerEl.appendText(answer.slice(lastIndex));
  }
}

/**
 * Render evidence or source cards with Open source navigation.
 */
export function renderEvidenceList(options: {
  app: App;
  container: HTMLElement;
  items: readonly EvidenceItem[];
  vaultName: string;
  isViewOpen: () => boolean;
}): void {
  const { app, container, items, vaultName, isViewOpen } = options;
  if (items.length === 0) {
    container.createEl("p", {
      cls: "opsbrain-meta",
      text: "No evidence items returned.",
    });
    return;
  }

  for (const item of items) {
    const card = container.createDiv({
      cls: "opsbrain-card",
      attr: { "data-citation-id": item.citation_id },
    });
    card.createEl("div", {
      cls: "opsbrain-card-title",
      text: `[${item.citation_id}] ${item.title}`,
    });
    const isLongExcerpt =
      item.excerpt.length > 260 || item.excerpt.split(/\r?\n/).length > 5;
    const excerptEl = card.createEl("p", {
      cls: isLongExcerpt
        ? "opsbrain-excerpt opsbrain-excerpt-clamped"
        : "opsbrain-excerpt",
      text: item.excerpt,
    });
    if (isLongExcerpt) {
      let expanded = false;
      const toggleExcerptBtn = card.createEl("button", {
        cls: "opsbrain-link-btn opsbrain-excerpt-toggle",
        text: "Show more",
        attr: { "aria-expanded": "false" },
      });
      toggleExcerptBtn.addEventListener("click", () => {
        expanded = !expanded;
        excerptEl.toggleClass("opsbrain-excerpt-clamped", !expanded);
        toggleExcerptBtn.setText(expanded ? "Show less" : "Show more");
        toggleExcerptBtn.setAttribute(
          "aria-expanded",
          expanded ? "true" : "false",
        );
      });
    }

    const footer = card.createDiv({ cls: "opsbrain-card-footer" });
    footer.createEl("span", {
      cls: "opsbrain-meta",
      text: `${item.document_type} · Version ${item.document_version}`,
    });

    const openBtn = footer.createEl("button", {
      cls: "opsbrain-open-source-btn",
      attr: { "aria-label": `Open source ${item.title}` },
    });
    openBtn.createSpan({ text: "Open source" });
    const iconSpan = openBtn.createSpan({ cls: "opsbrain-btn-icon" });
    setIcon(iconSpan, "external-link");

    openBtn.addEventListener("click", () => {
      void openEvidenceSourceNote(app, item, vaultName).then((result) => {
        if (!isViewOpen() || result.ok) {
          return;
        }
        const existingErr = card.querySelector(".opsbrain-source-error");
        existingErr?.remove();
        card.createEl("div", {
          cls: "opsbrain-meta opsbrain-source-error",
          text: result.reason,
        });
      });
    });
  }
}

/**
 * Render strategy, generator model, and traceable request ID footer.
 */
export function renderQueryFooter(
  container: HTMLElement,
  response: QueryResponse,
): void {
  const model = response.configuration?.generator_model;
  const parts = [response.strategy_used];
  if (model) {
    parts.push(model);
  }
  parts.push(`Request ID: ${response.request_id}`);
  container.createEl("div", {
    cls: "opsbrain-footer",
    text: parts.join(" · "),
  });
}
