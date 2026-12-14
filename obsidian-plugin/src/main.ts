import { MarkdownView, Modal, Plugin } from "obsidian";
import type { App } from "obsidian";

import { resolveActiveDocument } from "./active-note";
import type { ActiveDocumentResolution } from "./active-note";

function readActiveDocumentFromApp(app: App): ActiveDocumentResolution {
  const activeView = app.workspace.getActiveViewOfType(MarkdownView);
  const file = activeView?.file ?? null;
  if (!file) {
    return resolveActiveDocument(null, null);
  }

  const cache = app.metadataCache.getFileCache(file);
  return resolveActiveDocument(
    { path: file.path, basename: file.basename },
    cache?.frontmatter,
  );
}

class ActiveDocumentModal extends Modal {
  private readonly resolution: ActiveDocumentResolution;

  constructor(app: App, resolution: ActiveDocumentResolution) {
    super(app);
    this.resolution = resolution;
  }

  onOpen(): void {
    const { contentEl } = this;
    contentEl.empty();
    contentEl.addClass("opsbrain-modal");

    contentEl.createEl("h2", { text: "OpsBrain" });

    if (this.resolution.kind === "no_active_note") {
      const box = contentEl.createDiv({ cls: "opsbrain-status-box opsbrain-status-warn" });
      box.createEl("div", { cls: "opsbrain-label", text: "No active Markdown note" });
      box.createEl("p", {
        text: "Open a Markdown note in Obsidian before running this command.",
      });
      return;
    }

    if (this.resolution.kind === "missing_document_id") {
      const box = contentEl.createDiv({ cls: "opsbrain-status-box opsbrain-status-warn" });
      box.createEl("div", { cls: "opsbrain-label", text: "Missing document_id" });
      box.createEl("p", {
        text: `Note "${this.resolution.title}" (${this.resolution.filePath}) does not define a valid frontmatter document_id.`,
      });
      return;
    }

    this.renderField(contentEl, "Document ID", this.resolution.documentId);
    this.renderField(
      contentEl,
      "Document type",
      this.resolution.documentType ?? "Not specified",
    );
    this.renderField(contentEl, "File path", this.resolution.filePath);
  }

  onClose(): void {
    this.contentEl.empty();
  }

  private renderField(parent: HTMLElement, label: string, value: string): void {
    const row = parent.createDiv({ cls: "opsbrain-field" });
    row.createEl("div", { cls: "opsbrain-label", text: label });
    row.createEl("div", { cls: "opsbrain-value", text: value });
  }
}

export default class OpsBrainPlugin extends Plugin {
  async onload(): Promise<void> {
    this.addCommand({
      id: "show-active-document",
      name: "Show active document",
      callback: () => {
        const resolution = readActiveDocumentFromApp(this.app);
        new ActiveDocumentModal(this.app, resolution).open();
      },
    });
  }
}
