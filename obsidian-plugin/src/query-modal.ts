import { Modal, Notice, TFile } from "obsidian";
import type { App } from "obsidian";

import type { ActiveDocumentResolution } from "./active-note";
import { OpsBrainApiClient, OpsBrainApiError } from "./api-client";
import { resolveAnswerCitations } from "./citations";
import {
  buildActiveNoteQueryRequest,
  ContractValidationError,
} from "./query-response";
import {
  resolveSourceNoteTarget,
  verifySourceDocumentId,
} from "./source-note";
import type {
  EvidenceItem,
  OpsBrainPluginSettings,
  QueryResponse,
  ResponseMode,
} from "./types";

type ModalState =
  | { kind: "idle" }
  | { kind: "loading"; startedAt: number; mode: ResponseMode }
  | { kind: "success"; response: QueryResponse }
  | { kind: "abstained"; response: QueryResponse }
  | { kind: "error"; message: string; detail?: string };

function formatElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

async function openEvidenceSourceNote(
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

  await app.workspace.getLeaf(false).openFile(abstractFile);
  return { ok: true };
}

export class QueryModal extends Modal {
  private readonly resolution: ActiveDocumentResolution;
  private readonly apiClient: OpsBrainApiClient;
  private readonly settings: OpsBrainPluginSettings;

  private mode: ResponseMode;
  private questionText = "";
  private state: ModalState = { kind: "idle" };
  private isClosed = false;
  private activeRequestToken = 0;
  private timerInterval: ReturnType<typeof setInterval> | null = null;

  constructor(
    app: App,
    options: {
      resolution: ActiveDocumentResolution;
      apiClient: OpsBrainApiClient;
      settings: OpsBrainPluginSettings;
      initialMode: ResponseMode;
    },
  ) {
    super(app);
    this.resolution = options.resolution;
    this.apiClient = options.apiClient;
    this.settings = options.settings;
    this.mode = options.initialMode;
  }

  onOpen(): void {
    this.isClosed = false;
    this.render();
  }

  onClose(): void {
    this.isClosed = true;
    this.activeRequestToken += 1;
    this.clearLoadingTimer();
    this.contentEl.empty();
  }

  private clearLoadingTimer(): void {
    if (this.timerInterval !== null) {
      clearInterval(this.timerInterval);
      this.timerInterval = null;
    }
  }

  private render(): void {
    if (this.isClosed) {
      return;
    }

    const { contentEl } = this;
    contentEl.empty();
    contentEl.addClass("opsbrain-modal");

    const titleText =
      this.mode === "evidence_only"
        ? "OpsBrain · Search evidence"
        : "OpsBrain · Ask OpsBrain";
    contentEl.createEl("h2", { text: titleText });

    if (this.resolution.kind === "no_active_note") {
      const box = contentEl.createDiv({ cls: "opsbrain-status-box" });
      box.createEl("div", { cls: "opsbrain-label", text: "No active Markdown note" });
      box.createEl("p", {
        text: "Open a Markdown note with a frontmatter document_id before querying OpsBrain.",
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

    const contextRow = contentEl.createDiv({ cls: "opsbrain-field" });
    contextRow.createEl("div", { cls: "opsbrain-label", text: "Current document" });
    contextRow.createEl("div", {
      cls: "opsbrain-value",
      text: this.resolution.documentId,
    });

    const modeBar = contentEl.createDiv({ cls: "opsbrain-mode-bar" });
    const isLoading = this.state.kind === "loading";

    const evidenceBtn = modeBar.createEl("button", {
      text: "Search evidence",
      cls: this.mode === "evidence_only" ? "mod-cta" : "",
    });
    evidenceBtn.disabled = isLoading;
    evidenceBtn.addEventListener("click", () => {
      if (this.mode !== "evidence_only" && this.state.kind !== "loading") {
        this.mode = "evidence_only";
        this.state = { kind: "idle" };
        this.render();
      }
    });

    const answerBtn = modeBar.createEl("button", {
      text: "Ask OpsBrain",
      cls: this.mode === "answer" ? "mod-cta" : "",
    });
    answerBtn.disabled = isLoading;
    answerBtn.addEventListener("click", () => {
      if (this.mode !== "answer" && this.state.kind !== "loading") {
        this.mode = "answer";
        this.state = { kind: "idle" };
        this.render();
      }
    });

    const questionSection = contentEl.createDiv({ cls: "opsbrain-field" });
    questionSection.createEl("div", { cls: "opsbrain-label", text: "Question" });
    const textarea = questionSection.createEl("textarea", {
      cls: "opsbrain-textarea",
      attr: {
        rows: "3",
        placeholder: "Ask a question about this service or incident...",
      },
    });
    textarea.value = this.questionText;
    textarea.disabled = isLoading;
    textarea.addEventListener("input", () => {
      this.questionText = textarea.value;
    });
    textarea.addEventListener("keydown", (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        void this.submitQuery(this.mode);
      }
    });

    const actionBar = contentEl.createDiv({ cls: "opsbrain-action-bar" });
    actionBar.createEl("span", {
      cls: "opsbrain-meta",
      text: "Hybrid · Top 5",
    });

    const submitBtn = actionBar.createEl("button", {
      text: this.mode === "evidence_only" ? "Search" : "Ask",
      cls: "mod-cta",
    });
    submitBtn.disabled = isLoading;
    submitBtn.addEventListener("click", () => {
      void this.submitQuery(this.mode);
    });

    contentEl.createEl("hr", { cls: "opsbrain-divider" });

    this.renderState(contentEl);
  }

  private renderState(container: HTMLElement): void {
    if (this.state.kind === "idle") {
      container.createEl("p", {
        cls: "opsbrain-meta",
        text: "Enter a question and click Search or Ask (Ctrl+Enter).",
      });
      return;
    }

    if (this.state.kind === "loading") {
      const loadingBox = container.createDiv({ cls: "opsbrain-status-box" });
      loadingBox.createEl("div", {
        cls: "opsbrain-label",
        text:
          this.state.mode === "answer"
            ? "Processing question with local Ollama..."
            : "Searching authorized evidence...",
      });
      const timerEl = loadingBox.createEl("div", {
        cls: "opsbrain-timer",
        text: formatElapsed(Date.now() - this.state.startedAt),
      });
      this.clearLoadingTimer();
      this.timerInterval = setInterval(() => {
        if (this.isClosed || this.state.kind !== "loading") {
          this.clearLoadingTimer();
          return;
        }
        timerEl.setText(formatElapsed(Date.now() - this.state.startedAt));
      }, 1000);

      const stopBtn = loadingBox.createEl("button", { text: "Stop waiting" });
      stopBtn.addEventListener("click", () => {
        this.activeRequestToken += 1;
        this.clearLoadingTimer();
        this.state = { kind: "idle" };
        this.render();
      });
      return;
    }

    if (this.state.kind === "error") {
      const box = container.createDiv({ cls: "opsbrain-status-box opsbrain-error" });
      box.createEl("div", { cls: "opsbrain-label", text: "Request failed" });
      box.createEl("p", { text: this.state.message });
      if (this.state.detail) {
        box.createEl("div", { cls: "opsbrain-meta", text: this.state.detail });
      }
      const retryBtn = box.createEl("button", {
        text: "Retry",
        cls: "opsbrain-inline-btn",
      });
      retryBtn.addEventListener("click", () => {
        void this.submitQuery(this.mode);
      });
      return;
    }

    if (this.state.kind === "abstained") {
      const { response } = this.state;
      const box = container.createDiv({ cls: "opsbrain-status-box" });
      box.createEl("div", {
        cls: "opsbrain-label",
        text: "Chưa đủ bằng chứng để trả lời.",
      });
      box.createEl("p", {
        text: `Reason: ${response.abstention_reason ?? "insufficient_evidence"}`,
      });
      const btns = box.createDiv({ cls: "opsbrain-mode-bar" });
      if (response.response_mode === "answer") {
        const searchEvidenceBtn = btns.createEl("button", {
          text: "Search evidence",
        });
        searchEvidenceBtn.addEventListener("click", () => {
          this.mode = "evidence_only";
          void this.submitQuery("evidence_only");
        });
      }
      const askAgainBtn = btns.createEl("button", { text: "Ask again" });
      askAgainBtn.addEventListener("click", () => {
        this.state = { kind: "idle" };
        this.render();
      });
      this.renderFooter(container, response);
      return;
    }

    const { response } = this.state;
    if (response.status === "answered") {
      try {
        const resolved = resolveAnswerCitations(response);
        container.createEl("h3", { text: "Answer" });
        container.createDiv({ cls: "opsbrain-answer", text: resolved.answer });
        container.createEl("h3", { text: "Sources" });
        this.renderEvidenceList(container, resolved.sources);
      } catch (err) {
        const msg =
          err instanceof ContractValidationError
            ? err.message
            : "Invalid citation mapping in backend response.";
        const box = container.createDiv({ cls: "opsbrain-status-box opsbrain-error" });
        box.createEl("div", {
          cls: "opsbrain-label",
          text: "Blocked invalid answer",
        });
        box.createEl("p", { text: msg });
      }
      this.renderFooter(container, response);
      return;
    }

    container.createEl("h3", { text: "Retrieved evidence" });
    this.renderEvidenceList(container, response.evidence);
    this.renderFooter(container, response);
  }

  private renderEvidenceList(
    container: HTMLElement,
    items: readonly EvidenceItem[],
  ): void {
    if (items.length === 0) {
      container.createEl("p", {
        cls: "opsbrain-meta",
        text: "No evidence items returned.",
      });
      return;
    }

    for (const item of items) {
      const card = container.createDiv({ cls: "opsbrain-card" });
      card.createEl("div", {
        cls: "opsbrain-card-title",
        text: `[${item.citation_id}] ${item.title}`,
      });
      card.createEl("p", { cls: "opsbrain-excerpt", text: item.excerpt });

      const footer = card.createDiv({ cls: "opsbrain-card-footer" });
      footer.createEl("span", {
        cls: "opsbrain-meta",
        text: `${item.document_type} · Version ${item.document_version}`,
      });

      const openBtn = footer.createEl("button", { text: "Open source ↗" });
      openBtn.addEventListener("click", () => {
        void openEvidenceSourceNote(
          this.app,
          item,
          this.settings.vaultName,
        ).then((result) => {
          if (this.isClosed) {
            return;
          }
          if (result.ok) {
            this.close();
          } else {
            const existingErr = card.querySelector(".opsbrain-source-error");
            existingErr?.remove();
            card.createEl("div", {
              cls: "opsbrain-meta opsbrain-source-error",
              text: result.reason,
            });
          }
        });
      });
    }
  }

  private renderFooter(container: HTMLElement, response: QueryResponse): void {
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

  private async submitQuery(targetMode: ResponseMode): Promise<void> {
    if (this.state.kind === "loading" || this.resolution.kind !== "ok") {
      return;
    }

    let request;
    try {
      request = buildActiveNoteQueryRequest({
        question: this.questionText,
        responseMode: targetMode,
        activeDocumentId: this.resolution.documentId,
        strategy: "hybrid",
        topK: 5,
      });
    } catch (err) {
      this.state = {
        kind: "error",
        message: err instanceof Error ? err.message : String(err),
      };
      this.render();
      return;
    }

    const token = ++this.activeRequestToken;
    this.state = { kind: "loading", startedAt: Date.now(), mode: targetMode };
    this.render();

    const timeoutSeconds =
      targetMode === "answer"
        ? this.settings.answerTimeoutSeconds
        : this.settings.evidenceTimeoutSeconds;

    try {
      const response = await this.apiClient.query(request, {
        timeoutMs: Math.max(1, timeoutSeconds) * 1000,
      });
      if (this.isClosed || token !== this.activeRequestToken) {
        return;
      }
      this.clearLoadingTimer();
      this.state = response.abstained
        ? { kind: "abstained", response }
        : { kind: "success", response };
      this.render();
    } catch (err) {
      if (this.isClosed || token !== this.activeRequestToken) {
        return;
      }
      this.clearLoadingTimer();
      if (err instanceof OpsBrainApiError) {
        const detail = err.requestId ? `Request ID: ${err.requestId}` : undefined;
        this.state = { kind: "error", message: err.message, detail };
      } else {
        this.state = {
          kind: "error",
          message: err instanceof Error ? err.message : String(err),
        };
      }
      this.render();
    }
  }
}
