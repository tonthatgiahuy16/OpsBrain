import { ItemView, MarkdownView, setIcon } from "obsidian";
import type { App, WorkspaceLeaf } from "obsidian";

import { resolveActiveDocument } from "./active-note.ts";
import type { ActiveDocumentResolution } from "./active-note.ts";
import { OpsBrainApiClient, OpsBrainApiError } from "./api-client.ts";
import { resolveAnswerCitations } from "./citations.ts";
import {
  renderAnswerWithCitationChips,
  renderEvidenceList,
  renderQueryFooter,
} from "./evidence-renderer.ts";
import {
  buildQueryRequest,
  ContractValidationError,
} from "./query-response.ts";
import { renderStatusPanel } from "./status-panel.ts";
import type { DocStatusState } from "./status-panel.ts";
import type {
  OpsBrainPluginSettings,
  QueryRequest,
  QueryResponse,
  ResponseMode,
} from "./types";

export const VIEW_TYPE_OPSBRAIN = "opsbrain-sidebar-view";

type QueryViewState =
  | { kind: "idle" }
  | { kind: "loading"; startedAt: number; request: QueryRequest }
  | { kind: "success"; response: QueryResponse; request: QueryRequest }
  | { kind: "abstained"; response: QueryResponse; request: QueryRequest }
  | { kind: "error"; message: string; detail?: string; request?: QueryRequest };

function formatElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function readActiveDocumentFromApp(app: App): ActiveDocumentResolution {
  const activeView = app.workspace.getActiveViewOfType(MarkdownView);
  const activeFile = activeView?.file ?? app.workspace.getActiveFile();
  if (!activeFile || activeFile.extension !== "md") {
    return resolveActiveDocument(null, null);
  }
  const cache = app.metadataCache.getFileCache(activeFile);
  return resolveActiveDocument(
    { path: activeFile.path, basename: activeFile.basename },
    cache?.frontmatter,
  );
}

export class OpsBrainView extends ItemView {
  private readonly getSettings: () => OpsBrainPluginSettings;
  private readonly createClient: () => OpsBrainApiClient;

  private activeResolution: ActiveDocumentResolution = { kind: "no_active_note" };
  private docStatus: DocStatusState = { kind: "none" };
  private statusExpanded = false;

  private mode: ResponseMode = "answer";
  private questionText = "";
  private queryState: QueryViewState = { kind: "idle" };

  private statusRequestToken = 0;
  private queryRequestToken = 0;
  private timerInterval: ReturnType<typeof setInterval> | null = null;
  private isViewOpen = false;

  private statusSectionEl!: HTMLElement;
  private querySectionEl!: HTMLElement;
  private contextBannerEl!: HTMLElement;
  private resultSectionEl!: HTMLElement;

  constructor(
    leaf: WorkspaceLeaf,
    options: {
      getSettings: () => OpsBrainPluginSettings;
      createClient: () => OpsBrainApiClient;
    },
  ) {
    super(leaf);
    this.getSettings = options.getSettings;
    this.createClient = options.createClient;
  }

  getViewType(): string {
    return VIEW_TYPE_OPSBRAIN;
  }

  getDisplayText(): string {
    return "OpsBrain";
  }

  getIcon(): string {
    return "brain-circuit";
  }

  setMode(mode: ResponseMode): void {
    if (this.mode !== mode && this.queryState.kind !== "loading") {
      this.mode = mode;
      this.queryState = { kind: "idle" };
      if (this.isViewOpen) {
        this.renderQuerySection();
        this.renderContextBanner();
        this.renderResultSection();
      }
    }
  }

  resetSessionState(): void {
    this.statusRequestToken += 1;
    this.queryRequestToken += 1;
    this.clearLoadingTimer();
    this.questionText = "";
    this.queryState = { kind: "idle" };
    this.docStatus = { kind: "none" };
    if (this.isViewOpen) {
      this.renderQuerySection();
      this.renderContextBanner();
      this.renderResultSection();
      this.syncActiveNote(true);
    }
  }

  async onOpen(): Promise<void> {
    this.isViewOpen = true;
    const container = this.contentEl;
    container.empty();
    container.addClass("opsbrain-sidebar");

    this.statusSectionEl = container.createDiv({ cls: "opsbrain-section opsbrain-section-fixed" });
    this.querySectionEl = container.createDiv({ cls: "opsbrain-section opsbrain-section-fixed" });
    this.contextBannerEl = container.createDiv({ cls: "opsbrain-section-fixed" });
    this.resultSectionEl = container.createDiv({
      cls: "opsbrain-section opsbrain-section-scroll",
      attr: { role: "status", "aria-atomic": "true" },
    });

    this.registerEvent(
      this.app.workspace.on("active-leaf-change", () => {
        this.syncActiveNote();
      }),
    );
    this.registerEvent(
      this.app.workspace.on("file-open", () => {
        this.syncActiveNote();
      }),
    );
    this.registerEvent(
      this.app.metadataCache.on("changed", (file) => {
        if (
          this.activeResolution.kind !== "no_active_note" &&
          file.path === this.activeResolution.filePath
        ) {
          this.syncActiveNote();
        }
      }),
    );

    this.syncActiveNote(true);
  }

  async onClose(): Promise<void> {
    this.isViewOpen = false;
    this.statusRequestToken += 1;
    this.queryRequestToken += 1;
    this.clearLoadingTimer();
    this.contentEl.empty();
  }

  private clearLoadingTimer(): void {
    if (this.timerInterval !== null) {
      clearInterval(this.timerInterval);
      this.timerInterval = null;
    }
  }

  private syncActiveNote(forceRefresh = false): void {
    if (!this.isViewOpen) {
      return;
    }

    const next = readActiveDocumentFromApp(this.app);
    const prevId =
      this.activeResolution.kind === "ok"
        ? this.activeResolution.documentId
        : null;
    const prevType =
      this.activeResolution.kind === "ok"
        ? this.activeResolution.documentType
        : null;
    const nextId = next.kind === "ok" ? next.documentId : null;
    const nextType = next.kind === "ok" ? next.documentType : null;
    const sameState =
      !forceRefresh &&
      next.kind === this.activeResolution.kind &&
      prevId === nextId &&
      prevType === nextType &&
      (next.kind === "no_active_note" ||
        (this.activeResolution.kind !== "no_active_note" &&
          next.filePath === this.activeResolution.filePath));

    if (sameState) {
      return;
    }

    this.activeResolution = next;
    this.renderStatusSection();
    this.renderQuerySection();
    this.renderContextBanner();

    if (next.kind === "ok") {
      if (forceRefresh || prevId !== next.documentId) {
        void this.fetchDocumentStatus(next.documentId);
      }
    } else {
      this.statusRequestToken += 1;
      this.docStatus = { kind: "none" };
      this.renderStatusSection();
    }

    if (this.queryState.kind === "idle") {
      this.renderResultSection();
    }
  }

  private renderStatusSection(): void {
    renderStatusPanel({
      el: this.statusSectionEl,
      activeResolution: this.activeResolution,
      docStatus: this.docStatus,
      statusExpanded: this.statusExpanded,
      onRefresh: (documentId) => {
        void this.fetchDocumentStatus(documentId);
      },
      onToggleDetails: () => {
        this.statusExpanded = !this.statusExpanded;
        this.renderStatusSection();
      },
    });
  }

  private renderContextBanner(): void {
    const el = this.contextBannerEl;
    el.empty();

    if (
      this.queryState.kind !== "success" &&
      this.queryState.kind !== "abstained" &&
      !(this.queryState.kind === "error" && this.queryState.request)
    ) {
      return;
    }

    const submittedDocId = this.queryState.request?.context?.active_document_id;
    if (!submittedDocId) {
      return;
    }

    const activeDocId =
      this.activeResolution.kind === "ok"
        ? this.activeResolution.documentId
        : null;
    if (activeDocId !== submittedDocId) {
      el.createEl("div", {
        cls: "opsbrain-meta opsbrain-context-note",
        text: `Showing results for context: ${submittedDocId}`,
      });
    }
  }

  private async fetchDocumentStatus(documentId: string): Promise<void> {
    const token = ++this.statusRequestToken;
    this.docStatus = { kind: "loading", documentId };
    this.renderStatusSection();

    if (this.getSettings().apiToken.trim().length === 0) {
      this.docStatus = {
        kind: "unavailable",
        documentId,
        message: "Configure Bearer token in Settings to load index status.",
        isAuthOrMissing: true,
      };
      this.renderStatusSection();
      return;
    }

    try {
      const res = await this.createClient().getDocumentState(documentId, {
        timeoutMs: 15_000,
      });
      if (!this.isViewOpen || token !== this.statusRequestToken) {
        return;
      }
      this.docStatus = {
        kind: "loaded",
        document: res.document,
        requestId: res.request_id,
      };
    } catch (err) {
      if (!this.isViewOpen || token !== this.statusRequestToken) {
        return;
      }
      const message =
        err instanceof OpsBrainApiError
          ? err.status === 404
            ? "Status unavailable (404)"
            : err.message
          : err instanceof Error
            ? err.message
            : String(err);
      this.docStatus = {
        kind: "unavailable",
        documentId,
        message,
        isAuthOrMissing:
          err instanceof OpsBrainApiError &&
          (err.status === 401 || err.status === 403 || err.status === 404),
      };
    }
    this.renderStatusSection();
  }

  private renderQuerySection(): void {
    const el = this.querySectionEl;
    el.empty();

    const isLoading = this.queryState.kind === "loading";
    const hasActiveDoc = this.activeResolution.kind === "ok";

    const modeBar = el.createDiv({ cls: "opsbrain-mode-bar" });
    const evidenceBtn = modeBar.createEl("button", {
      text: "Search evidence",
      cls: this.mode === "evidence_only" ? "mod-cta" : "",
    });
    evidenceBtn.disabled = isLoading;
    evidenceBtn.addEventListener("click", () => {
      this.setMode("evidence_only");
    });

    const answerBtn = modeBar.createEl("button", {
      text: "Ask OpsBrain",
      cls: this.mode === "answer" ? "mod-cta" : "",
    });
    answerBtn.disabled = isLoading;
    answerBtn.addEventListener("click", () => {
      this.setMode("answer");
    });

    const textarea = el.createEl("textarea", {
      cls: "opsbrain-textarea",
      attr: {
        rows: "3",
        placeholder: hasActiveDoc
          ? "Ask a question about this note or the whole vault..."
          : "Ask a question across the whole OpsBrain vault...",
        "aria-label": "Question",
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

    const actionBar = el.createDiv({ cls: "opsbrain-action-bar" });
    actionBar.createEl("span", {
      cls: "opsbrain-meta",
      text: hasActiveDoc ? "Hybrid · Top 5 · Active context" : "Hybrid · Top 5 · Vault-wide",
    });

    const submitBtn = actionBar.createEl("button", {
      text: this.mode === "evidence_only" ? "Search" : "Ask",
      cls: "mod-cta",
      attr: { "aria-busy": isLoading ? "true" : "false" },
    });
    submitBtn.disabled = isLoading;
    submitBtn.addEventListener("click", () => {
      void this.submitQuery(this.mode);
    });
  }

  private renderResultSection(): void {
    const el = this.resultSectionEl;
    el.empty();

    if (this.queryState.kind === "idle") {
      el.createEl("p", {
        cls: "opsbrain-meta",
        text: "Results and citations will stay visible here while you open source notes.",
      });
      return;
    }

    if (this.queryState.kind === "loading") {
      const box = el.createDiv({ cls: "opsbrain-status-box" });
      const head = box.createDiv({ cls: "opsbrain-inline-status" });
      const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
      setIcon(iconEl, "clock");
      head.createSpan({
        text:
          this.queryState.request.response_mode === "answer"
            ? "Processing with local Ollama..."
            : "Searching authorized evidence...",
      });

      const timerEl = box.createEl("div", {
        cls: "opsbrain-timer",
        text: formatElapsed(Date.now() - this.queryState.startedAt),
      });
      this.clearLoadingTimer();
      const startedAt = this.queryState.startedAt;
      this.timerInterval = setInterval(() => {
        if (!this.isViewOpen || this.queryState.kind !== "loading") {
          this.clearLoadingTimer();
          return;
        }
        timerEl.setText(formatElapsed(Date.now() - startedAt));
      }, 1000);

      const stopBtn = box.createEl("button", { text: "Stop waiting" });
      stopBtn.addEventListener("click", () => {
        this.queryRequestToken += 1;
        this.clearLoadingTimer();
        this.queryState = { kind: "idle" };
        this.renderQuerySection();
        this.renderContextBanner();
        this.renderResultSection();
      });
      return;
    }

    if (this.queryState.kind === "error") {
      const failedRequest = this.queryState.request;
      const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-error" });
      const head = box.createDiv({ cls: "opsbrain-inline-status" });
      const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
      setIcon(iconEl, "x-circle");
      head.createSpan({ text: "Request failed" });
      box.createEl("p", { text: this.queryState.message });
      if (this.queryState.detail) {
        box.createEl("div", { cls: "opsbrain-meta", text: this.queryState.detail });
      }
      if (failedRequest) {
        const retryBtn = box.createEl("button", {
          text: "Retry",
          cls: "opsbrain-inline-btn",
        });
        retryBtn.addEventListener("click", () => {
          void this.executeQuery(failedRequest);
        });
      }
      return;
    }

    if (this.queryState.kind === "abstained") {
      const { response, request: submittedRequest } = this.queryState;
      const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-abstained" });
      const head = box.createDiv({ cls: "opsbrain-inline-status" });
      const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
      setIcon(iconEl, "alert-triangle");
      head.createSpan({ text: "Chưa đủ bằng chứng để trả lời." });
      box.createEl("p", {
        text: `Reason: ${response.abstention_reason ?? "insufficient_evidence"}`,
      });
      const btns = box.createDiv({ cls: "opsbrain-mode-bar" });
      if (response.response_mode === "answer") {
        const searchBtn = btns.createEl("button", { text: "Search evidence" });
        searchBtn.addEventListener("click", () => {
          this.mode = "evidence_only";
          void this.executeQuery({
            ...submittedRequest,
            response_mode: "evidence_only",
          });
        });
      }
      const askAgainBtn = btns.createEl("button", { text: "Ask again" });
      askAgainBtn.addEventListener("click", () => {
        this.queryState = { kind: "idle" };
        this.renderContextBanner();
        this.renderResultSection();
      });
      renderQueryFooter(el, response);
      return;
    }

    const { response } = this.queryState;
    const vaultName = this.getSettings().vaultName;
    if (response.status === "answered") {
      try {
        const resolved = resolveAnswerCitations(response);
        el.createEl("h4", { text: "Answer" });
        const answerEl = el.createDiv({ cls: "opsbrain-answer" });
        renderAnswerWithCitationChips(answerEl, resolved.answer, el);
        el.createEl("h4", { text: "Sources" });
        renderEvidenceList({
          app: this.app,
          container: el,
          items: resolved.sources,
          vaultName,
          isViewOpen: () => this.isViewOpen,
        });
      } catch (err) {
        const msg =
          err instanceof ContractValidationError
            ? err.message
            : "Invalid citation mapping in backend response.";
        const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-error" });
        box.createEl("div", { cls: "opsbrain-label", text: "Blocked invalid answer" });
        box.createEl("p", { text: msg });
      }
      renderQueryFooter(el, response);
      return;
    }

    el.createEl("h4", { text: "Retrieved evidence" });
    renderEvidenceList({
      app: this.app,
      container: el,
      items: response.evidence,
      vaultName,
      isViewOpen: () => this.isViewOpen,
    });
    renderQueryFooter(el, response);
  }

  private async submitQuery(targetMode: ResponseMode): Promise<void> {
    if (this.queryState.kind === "loading") {
      return;
    }

    const activeDocumentId =
      this.activeResolution.kind === "ok"
        ? this.activeResolution.documentId
        : null;

    let request: QueryRequest;
    try {
      request = buildQueryRequest({
        question: this.questionText,
        responseMode: targetMode,
        activeDocumentId,
        strategy: "hybrid",
        topK: 5,
      });
    } catch (err) {
      this.queryState = {
        kind: "error",
        message: err instanceof Error ? err.message : String(err),
      };
      this.renderContextBanner();
      this.renderResultSection();
      return;
    }

    await this.executeQuery(request);
  }

  private async executeQuery(request: QueryRequest): Promise<void> {
    if (this.queryState.kind === "loading") {
      return;
    }

    const token = ++this.queryRequestToken;
    this.queryState = {
      kind: "loading",
      startedAt: Date.now(),
      request,
    };
    this.renderQuerySection();
    this.renderContextBanner();
    this.renderResultSection();

    const settings = this.getSettings();
    const timeoutSeconds =
      request.response_mode === "answer"
        ? settings.answerTimeoutSeconds
        : settings.evidenceTimeoutSeconds;

    try {
      const response = await this.createClient().query(request, {
        timeoutMs: Math.max(1, timeoutSeconds) * 1000,
      });
      if (!this.isViewOpen || token !== this.queryRequestToken) {
        return;
      }
      this.clearLoadingTimer();
      this.queryState = response.abstained
        ? { kind: "abstained", response, request }
        : { kind: "success", response, request };
    } catch (err) {
      if (!this.isViewOpen || token !== this.queryRequestToken) {
        return;
      }
      this.clearLoadingTimer();
      if (err instanceof OpsBrainApiError) {
        const detail = err.requestId ? `Request ID: ${err.requestId}` : undefined;
        this.queryState = {
          kind: "error",
          message: err.message,
          detail,
          request,
        };
      } else {
        this.queryState = {
          kind: "error",
          message: err instanceof Error ? err.message : String(err),
          request,
        };
      }
    }

    this.renderQuerySection();
    this.renderContextBanner();
    this.renderResultSection();
  }
}
