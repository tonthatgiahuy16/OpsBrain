import { MarkdownView, Modal, Plugin, requestUrl } from "obsidian";
import type { App, WorkspaceLeaf } from "obsidian";

import { resolveActiveDocument } from "./active-note.ts";
import type { ActiveDocumentResolution } from "./active-note.ts";
import { OpsBrainApiClient } from "./api-client.ts";
import type { HttpRequest, HttpResponse } from "./api-client.ts";
import { OpsBrainView, VIEW_TYPE_OPSBRAIN } from "./opsbrain-view.ts";
import { OpsBrainSettingTab } from "./settings.ts";
import { DEFAULT_SETTINGS } from "./types.ts";
import type { OpsBrainPluginSettings, ResponseMode } from "./types";

function readActiveDocumentFromApp(app: App): ActiveDocumentResolution {
  const activeView = app.workspace.getActiveViewOfType(MarkdownView);
  const file = activeView?.file ?? app.workspace.getActiveFile();
  if (!file || file.extension !== "md") {
    return resolveActiveDocument(null, null);
  }

  const cache = app.metadataCache.getFileCache(file);
  return resolveActiveDocument(
    { path: file.path, basename: file.basename },
    cache?.frontmatter,
  );
}

async function obsidianHttpTransport(req: HttpRequest): Promise<HttpResponse> {
  const res = await requestUrl({
    url: req.url,
    method: req.method,
    headers: req.headers,
    body: req.body,
    throw: false,
  });
  return {
    status: res.status,
    text: res.text,
    json: res.json,
  };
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
      const box = contentEl.createDiv({ cls: "opsbrain-status-box" });
      box.createEl("div", { cls: "opsbrain-label", text: "No active Markdown note" });
      box.createEl("p", {
        text: "Open a Markdown note in Obsidian before running this command.",
      });
      return;
    }

    if (this.resolution.kind === "missing_document_id") {
      const box = contentEl.createDiv({ cls: "opsbrain-status-box" });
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
  settings: OpsBrainPluginSettings = { ...DEFAULT_SETTINGS };

  async onload(): Promise<void> {
    await this.loadPersistedSettings();
    this.addSettingTab(new OpsBrainSettingTab(this.app, this));

    this.registerView(
      VIEW_TYPE_OPSBRAIN,
      (leaf) =>
        new OpsBrainView(leaf, {
          getSettings: () => this.settings,
          createClient: () =>
            new OpsBrainApiClient({
              baseUrl: this.settings.apiBaseUrl,
              token: this.settings.apiToken,
              transport: obsidianHttpTransport,
            }),
        }),
    );

    this.addRibbonIcon("brain-circuit", "Open OpsBrain sidebar", () => {
      void this.activateView();
    });

    this.addCommand({
      id: "open-sidebar",
      name: "Open sidebar",
      callback: () => {
        void this.activateView();
      },
    });

    this.addCommand({
      id: "show-active-document",
      name: "Show active document",
      callback: () => {
        const resolution = readActiveDocumentFromApp(this.app);
        new ActiveDocumentModal(this.app, resolution).open();
      },
    });

    this.addCommand({
      id: "search-evidence",
      name: "Search evidence",
      callback: () => {
        void this.activateView("evidence_only");
      },
    });

    this.addCommand({
      id: "ask-opsbrain",
      name: "Ask OpsBrain",
      callback: () => {
        void this.activateView("answer");
      },
    });
  }

  async loadPersistedSettings(): Promise<void> {
    const loaded = (await this.loadData()) as Partial<OpsBrainPluginSettings> | null;
    this.settings = {
      ...DEFAULT_SETTINGS,
      ...(loaded ?? {}),
      apiToken: "",
    };
  }

  async savePersistedSettings(): Promise<void> {
    const { apiToken: _ignored, ...nonSecretSettings } = this.settings;
    await this.saveData(nonSecretSettings);
  }

  notifyConnectionConfigChanged(): void {
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW_TYPE_OPSBRAIN)) {
      if (leaf.view instanceof OpsBrainView) {
        leaf.view.resetSessionState();
      }
    }
  }

  private async activateView(mode?: ResponseMode): Promise<void> {
    const { workspace } = this.app;
    let leaf: WorkspaceLeaf | null =
      workspace.getLeavesOfType(VIEW_TYPE_OPSBRAIN)[0] ?? null;

    if (!leaf) {
      leaf = workspace.getRightLeaf(false);
      if (leaf) {
        await leaf.setViewState({ type: VIEW_TYPE_OPSBRAIN, active: true });
      }
    }

    if (leaf) {
      await workspace.revealLeaf(leaf);
      if (mode && leaf.view instanceof OpsBrainView) {
        leaf.view.setMode(mode);
      }
    }
  }
}
