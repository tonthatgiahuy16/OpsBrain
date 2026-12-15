import { OpsBrainApiError } from "./api-client.ts";
import {
  buildSingleDocumentReindexRequest,
  createIdempotencyKey,
  isTerminalReindexStatus,
} from "./reindex-job.ts";
import type {
  ReindexJobCreateResponse,
  ReindexJobStateResponse,
  ReindexRequest,
  ReindexTarget,
} from "./types";

export type PollingPauseReason =
  | "polling_deadline"
  | "request_timeout"
  | "status_fetch_failed";

export interface ReindexRetrySnapshot {
  documentId: string;
  request: ReindexRequest;
  idempotencyKey: string;
}

export type ReindexControllerState =
  | { kind: "idle" }
  | {
      kind: "confirming";
      documentId: string;
      target: ReindexTarget;
      reason: string;
    }
  | {
      kind: "submitting";
      documentId: string;
      request: ReindexRequest;
      idempotencyKey: string;
      startedAt: number;
    }
  | {
      kind: "tracking";
      documentId: string;
      jobId: string;
      target: ReindexTarget;
      status: "queued" | "running";
      startedAt: number;
      pollingPaused: boolean;
      pauseReason?: PollingPauseReason;
      pollInFlight: boolean;
      lastPollError?: string;
      lastSnapshot?: ReindexJobStateResponse;
    }
  | {
      kind: "completed";
      documentId: string;
      target: ReindexTarget;
      job: ReindexJobStateResponse;
    }
  | {
      kind: "completed_with_errors";
      documentId: string;
      target: ReindexTarget;
      job: ReindexJobStateResponse;
    }
  | {
      kind: "failed";
      documentId: string;
      message: string;
      detail?: string;
      job?: ReindexJobStateResponse;
      retrySnapshot?: ReindexRetrySnapshot;
    };

export interface ReindexApiPort {
  createReindexJob(
    request: ReindexRequest,
    idempotencyKey: string,
  ): Promise<ReindexJobCreateResponse>;
  getReindexJob(
    jobId: string,
    options?: {
      expectedScopeType?: string;
      expectedTarget?: ReindexTarget;
    },
  ): Promise<ReindexJobStateResponse>;
}

export interface ReindexControllerOptions {
  getClient: () => ReindexApiPort;
  hasToken: () => boolean;
  onStateChange: (state: ReindexControllerState) => void;
  onJobTerminal?: (documentId: string, job: ReindexJobStateResponse) => void;
  pollIntervalMs?: number;
  maxPollDurationMs?: number;
  now?: () => number;
  generateKey?: () => string;
}

function isSafeRetryError(err: unknown): boolean {
  if (!(err instanceof OpsBrainApiError)) {
    return true;
  }
  return (
    err.kind === "timeout" ||
    err.kind === "network" ||
    err.kind === "unavailable"
  );
}

function formatSubmitError(err: unknown): { message: string; detail?: string } {
  if (err instanceof OpsBrainApiError) {
    const detail = err.requestId ? `Request ID: ${err.requestId}` : undefined;
    if (err.status === 401) {
      return {
        message: "Authentication failed. Check your OpsBrain Bearer token.",
        detail,
      };
    }
    if (err.status === 403) {
      return {
        message: "Permission denied: your token lacks index:rebuild capability.",
        detail,
      };
    }
    if (err.status === 404) {
      return {
        message: "Document or reindex context is unavailable (404).",
        detail,
      };
    }
    if (err.status === 409) {
      return {
        message:
          err.code === "idempotency_conflict"
            ? "Idempotency conflict: payload changed for an existing key. Start a new request."
            : `Reindex conflict (${err.code ?? "409"}).`,
        detail,
      };
    }
    if (err.status === 422) {
      return {
        message: `Invalid reindex input (${err.code ?? "422"}).`,
        detail,
      };
    }
    if (err.status === 503) {
      return {
        message:
          "Backend or derived configuration is temporarily unavailable (503).",
        detail,
      };
    }
    return { message: err.message, detail };
  }
  return { message: err instanceof Error ? err.message : String(err) };
}

/**
 * Manage single-document reindex confirmation, idempotent submission, polling, and cleanup.
 */
export class ReindexController {
  private readonly getClient: () => ReindexApiPort;
  private readonly hasToken: () => boolean;
  private readonly onStateChange: (state: ReindexControllerState) => void;
  private readonly onJobTerminal?: (
    documentId: string,
    job: ReindexJobStateResponse,
  ) => void;
  private readonly pollIntervalMs: number;
  private readonly maxPollDurationMs: number;
  private readonly now: () => number;
  private readonly generateKey: () => string;

  private state: ReindexControllerState = { kind: "idle" };
  private activeDocumentId: string | null = null;
  private readonly savedStatesByDoc = new Map<string, ReindexControllerState>();
  private readonly inFlightPolls = new Map<string, Promise<void>>();
  private runGeneration = 0;
  private pollTimerToken = 0;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;

  constructor(options: ReindexControllerOptions) {
    this.getClient = options.getClient;
    this.hasToken = options.hasToken;
    this.onStateChange = options.onStateChange;
    this.onJobTerminal = options.onJobTerminal;
    this.pollIntervalMs = options.pollIntervalMs ?? 3_000;
    this.maxPollDurationMs = options.maxPollDurationMs ?? 120_000;
    this.now = options.now ?? (() => Date.now());
    this.generateKey = options.generateKey ?? createIdempotencyKey;
  }

  getState(): ReindexControllerState {
    return this.state;
  }

  hasActiveTimer(): boolean {
    return this.pollTimer !== null;
  }

  setActiveDocument(documentId: string | null): void {
    if (this.activeDocumentId === documentId) {
      return;
    }

    if (this.activeDocumentId !== null) {
      if (
        this.state.kind === "submitting" ||
        this.state.kind === "tracking" ||
        this.state.kind === "completed" ||
        this.state.kind === "completed_with_errors" ||
        this.state.kind === "failed"
      ) {
        this.savedStatesByDoc.set(this.activeDocumentId, this.state);
      } else {
        this.savedStatesByDoc.delete(this.activeDocumentId);
      }
    }

    this.activeDocumentId = documentId;
    this.pollTimerToken += 1;
    this.clearPollTimer();

    const restored =
      documentId !== null ? this.savedStatesByDoc.get(documentId) : undefined;
    if (!restored) {
      if (this.state.kind !== "idle") {
        this.state = { kind: "idle" };
        if (!this.disposed) {
          this.onStateChange(this.state);
        }
      }
      return;
    }

    if (restored.kind === "tracking") {
      const nextTracking: ReindexControllerState = {
        ...restored,
        pollInFlight: this.inFlightPolls.has(restored.jobId),
      };
      this.commitDocumentState(restored.documentId, nextTracking);
      if (!nextTracking.pollingPaused) {
        void this.pollJob(
          nextTracking.jobId,
          nextTracking.documentId,
          nextTracking.target,
          nextTracking.startedAt,
          this.runGeneration,
          { notifyTerminal: true },
        );
      }
      return;
    }

    if (
      (restored.kind === "completed" ||
        restored.kind === "completed_with_errors" ||
        (restored.kind === "failed" && restored.job !== undefined)) &&
      documentId !== null
    ) {
      const job = restored.job!;
      const target = job.targets[0] ?? "chunks";
      const verifying: ReindexControllerState = {
        kind: "tracking",
        documentId,
        jobId: job.job_id,
        target,
        status: "running",
        startedAt: this.now(),
        pollingPaused: false,
        pollInFlight: this.inFlightPolls.has(job.job_id),
      };
      this.commitDocumentState(documentId, verifying);
      void this.pollJob(
        job.job_id,
        documentId,
        target,
        verifying.startedAt,
        this.runGeneration,
        { notifyTerminal: false },
      );
      return;
    }

    this.commitDocumentState(documentId!, restored);
  }

  resetSession(): void {
    this.runGeneration += 1;
    this.pollTimerToken += 1;
    this.clearPollTimer();
    this.savedStatesByDoc.clear();
    this.inFlightPolls.clear();
    if (this.state.kind !== "idle") {
      this.state = { kind: "idle" };
      if (!this.disposed) {
        this.onStateChange(this.state);
      }
    }
  }

  dispose(): void {
    this.disposed = true;
    this.runGeneration += 1;
    this.pollTimerToken += 1;
    this.clearPollTimer();
    this.savedStatesByDoc.clear();
    this.inFlightPolls.clear();
    this.state = { kind: "idle" };
  }

  openConfirm(
    documentId: string,
    target: ReindexTarget = "chunks",
    reason = "Manual reindex from Obsidian",
  ): void {
    if (this.disposed) {
      return;
    }
    if (this.state.kind === "submitting" || this.state.kind === "tracking") {
      return;
    }
    this.activeDocumentId = documentId;
    this.state = {
      kind: "confirming",
      documentId,
      target,
      reason,
    };
    this.onStateChange(this.state);
  }

  updateDraft(target: ReindexTarget, reason: string): void {
    if (this.state.kind !== "confirming") {
      return;
    }
    this.state = {
      ...this.state,
      target,
      reason,
    };
  }

  cancelConfirm(): void {
    if (this.state.kind === "confirming") {
      if (this.activeDocumentId !== null) {
        this.savedStatesByDoc.delete(this.activeDocumentId);
      }
      this.state = { kind: "idle" };
      if (!this.disposed) {
        this.onStateChange(this.state);
      }
    }
  }

  dismiss(): void {
    this.pollTimerToken += 1;
    this.clearPollTimer();
    if (this.activeDocumentId !== null) {
      this.savedStatesByDoc.delete(this.activeDocumentId);
    }
    this.state = { kind: "idle" };
    if (!this.disposed) {
      this.onStateChange(this.state);
    }
  }

  stopTracking(): void {
    if (this.state.kind !== "tracking") {
      return;
    }
    this.pollTimerToken += 1;
    this.clearPollTimer();
    if (this.activeDocumentId !== null) {
      this.savedStatesByDoc.delete(this.activeDocumentId);
    }
    this.state = { kind: "idle" };
    if (!this.disposed) {
      this.onStateChange(this.state);
    }
  }

  async submit(options?: {
    documentId?: string;
    target?: ReindexTarget;
    reason?: string;
  }): Promise<void> {
    if (this.disposed) {
      return;
    }
    if (this.state.kind === "submitting" || this.state.kind === "tracking") {
      return;
    }

    const documentId =
      options?.documentId ??
      (this.state.kind === "confirming"
        ? this.state.documentId
        : this.activeDocumentId);
    if (this.activeDocumentId === null && documentId && documentId.trim().length > 0) {
      this.activeDocumentId = documentId.trim();
    }
    const target =
      options?.target ??
      (this.state.kind === "confirming" ? this.state.target : "chunks");
    const reason =
      options?.reason ??
      (this.state.kind === "confirming" ? this.state.reason : "");

    let request: ReindexRequest;
    try {
      request = buildSingleDocumentReindexRequest({
        documentId,
        target,
        reason,
      });
    } catch (err) {
      const failedDocId = documentId ?? "";
      const failedState: ReindexControllerState = {
        kind: "failed",
        documentId: failedDocId,
        message: err instanceof Error ? err.message : String(err),
      };
      if (failedDocId.length > 0) {
        this.commitDocumentState(failedDocId, failedState);
      } else {
        this.state = failedState;
        this.onStateChange(failedState);
      }
      return;
    }

    const docId = request.scope.document_ids[0];
    this.activeDocumentId = this.activeDocumentId ?? docId;

    if (!this.hasToken()) {
      this.commitDocumentState(docId, {
        kind: "failed",
        documentId: docId,
        message:
          "API Bearer token is missing. Configure it in OpsBrain plugin settings.",
      });
      return;
    }

    const idempotencyKey = this.generateKey();
    await this.executeSubmit({
      documentId: docId,
      request,
      idempotencyKey,
    });
  }

  async retryLastSubmit(): Promise<void> {
    if (this.disposed || this.state.kind !== "failed") {
      return;
    }
    const snapshot = this.state.retrySnapshot;
    if (!snapshot) {
      return;
    }
    if (!this.hasToken()) {
      this.commitDocumentState(snapshot.documentId, {
        ...this.state,
        message:
          "API Bearer token is missing. Configure it in OpsBrain plugin settings.",
      });
      return;
    }
    await this.executeSubmit(snapshot);
  }

  async refreshTrackingNow(): Promise<void> {
    if (this.disposed || this.state.kind !== "tracking") {
      return;
    }
    const { jobId, documentId, target, startedAt } = this.state;
    this.pollTimerToken += 1;
    this.clearPollTimer();
    await this.pollJob(
      jobId,
      documentId,
      target,
      startedAt,
      this.runGeneration,
      { notifyTerminal: true },
    );
  }

  private async executeSubmit(snapshot: ReindexRetrySnapshot): Promise<void> {
    const gen = this.runGeneration;
    const startedAt = this.now();
    this.pollTimerToken += 1;
    this.clearPollTimer();
    this.commitDocumentState(snapshot.documentId, {
      kind: "submitting",
      documentId: snapshot.documentId,
      request: snapshot.request,
      idempotencyKey: snapshot.idempotencyKey,
      startedAt,
    });

    let created: ReindexJobCreateResponse;
    try {
      created = await this.getClient().createReindexJob(
        snapshot.request,
        snapshot.idempotencyKey,
      );
    } catch (err) {
      if (this.disposed || gen !== this.runGeneration) {
        return;
      }
      const formatted = formatSubmitError(err);
      this.commitDocumentState(snapshot.documentId, {
        kind: "failed",
        documentId: snapshot.documentId,
        message: formatted.message,
        detail: formatted.detail,
        retrySnapshot: isSafeRetryError(err) ? snapshot : undefined,
      });
      return;
    }

    if (this.disposed || gen !== this.runGeneration) {
      return;
    }

    const target = snapshot.request.targets[0];
    if (
      created.scope_type !== "documents" ||
      created.targets.length !== 1 ||
      created.targets[0] !== target
    ) {
      this.commitDocumentState(snapshot.documentId, {
        kind: "failed",
        documentId: snapshot.documentId,
        message: "Reindex response does not match requested scope or target.",
      });
      return;
    }

    if (created.requested_document_count === 0) {
      this.applyTerminalJob(
        snapshot.documentId,
        target,
        {
          request_id: created.request_id,
          job_id: created.job_id,
          status: "completed",
          scope_type: created.scope_type,
          targets: created.targets,
          configuration: null,
          summary: { requested: 0, rebuilt: 0, skipped: 0, failed: 0 },
          failures: [],
          submitted_at: null,
          started_at: null,
          completed_at: null,
        },
        true,
      );
      return;
    }

    if (isTerminalReindexStatus(created.status)) {
      await this.fetchTerminalJobAfterCreate(
        gen,
        snapshot.documentId,
        created.job_id,
        target,
        startedAt,
      );
      return;
    }

    this.commitDocumentState(snapshot.documentId, {
      kind: "tracking",
      documentId: snapshot.documentId,
      jobId: created.job_id,
      target,
      status: created.status === "running" ? "running" : "queued",
      startedAt,
      pollingPaused: false,
      pollInFlight: false,
    });
    if (this.activeDocumentId === snapshot.documentId) {
      this.scheduleNextPoll(this.pollTimerToken, snapshot.documentId);
    }
  }

  private async fetchTerminalJobAfterCreate(
    gen: number,
    documentId: string,
    jobId: string,
    target: ReindexTarget,
    startedAt: number,
  ): Promise<void> {
    if (this.inFlightPolls.has(jobId)) {
      await this.inFlightPolls.get(jobId);
      return;
    }

    const run = (async () => {
      try {
        const job = await this.getClient().getReindexJob(jobId, {
          expectedScopeType: "documents",
          expectedTarget: target,
        });
        if (this.disposed || gen !== this.runGeneration) {
          return;
        }
        if (
          job.scope_type !== "documents" ||
          job.targets.length !== 1 ||
          job.targets[0] !== target
        ) {
          this.commitDocumentState(documentId, {
            kind: "failed",
            documentId,
            message:
              "Reindex job state does not match requested scope or target.",
          });
          return;
        }
        if (!isTerminalReindexStatus(job.status)) {
          this.commitDocumentState(documentId, {
            kind: "tracking",
            documentId,
            jobId,
            target,
            status: job.status === "running" ? "running" : "queued",
            startedAt,
            pollingPaused: false,
            pollInFlight: false,
            lastSnapshot: job,
          });
          if (this.activeDocumentId === documentId) {
            this.scheduleNextPoll(this.pollTimerToken, documentId);
          }
          return;
        }
        this.applyTerminalJob(documentId, target, job, true);
      } catch (err) {
        if (this.disposed || gen !== this.runGeneration) {
          return;
        }
        if (
          err instanceof OpsBrainApiError &&
          (err.kind === "authentication" ||
            err.status === 401 ||
            err.status === 403 ||
            err.status === 404 ||
            err.kind === "contract")
        ) {
          const formatted = formatSubmitError(err);
          this.commitDocumentState(documentId, {
            kind: "failed",
            documentId,
            message: formatted.message,
            detail: formatted.detail,
          });
          return;
        }
        const message = err instanceof Error ? err.message : String(err);
        const pauseReason: PollingPauseReason =
          err instanceof OpsBrainApiError && err.kind === "timeout"
            ? "request_timeout"
            : "status_fetch_failed";
        this.commitDocumentState(documentId, {
          kind: "tracking",
          documentId,
          jobId,
          target,
          status: "running",
          startedAt,
          pollingPaused: true,
          pauseReason,
          pollInFlight: false,
          lastPollError: message,
        });
      } finally {
        this.inFlightPolls.delete(jobId);
      }
    })();

    this.inFlightPolls.set(jobId, run);
    await run;
  }

  private scheduleNextPoll(timerToken: number, documentId: string): void {
    this.clearPollTimer();
    if (
      this.disposed ||
      timerToken !== this.pollTimerToken ||
      this.activeDocumentId !== documentId
    ) {
      return;
    }
    if (this.state.kind !== "tracking" || this.state.pollingPaused) {
      return;
    }
    if (this.now() - this.state.startedAt >= this.maxPollDurationMs) {
      this.commitDocumentState(documentId, {
        ...this.state,
        pollingPaused: true,
        pauseReason: "polling_deadline",
      });
      return;
    }
    const gen = this.runGeneration;
    const { jobId, target, startedAt } = this.state;
    this.pollTimer = setTimeout(() => {
      this.pollTimer = null;
      if (
        this.disposed ||
        timerToken !== this.pollTimerToken ||
        this.activeDocumentId !== documentId
      ) {
        return;
      }
      void this.pollJob(jobId, documentId, target, startedAt, gen, {
        notifyTerminal: true,
      });
    }, this.pollIntervalMs);
  }

  private async pollJob(
    jobId: string,
    documentId: string,
    target: ReindexTarget,
    startedAt: number,
    gen: number,
    options: { notifyTerminal: boolean },
  ): Promise<void> {
    const existing = this.inFlightPolls.get(jobId);
    if (existing) {
      await existing;
      return;
    }

    const current = this.savedStatesByDoc.get(documentId);
    if (current && current.kind === "tracking") {
      this.commitDocumentState(documentId, {
        ...current,
        pollInFlight: true,
        lastPollError: undefined,
      });
    }

    const run = (async () => {
      try {
        const job = await this.getClient().getReindexJob(jobId, {
          expectedScopeType: "documents",
          expectedTarget: target,
        });
        if (
          this.disposed ||
          gen !== this.runGeneration ||
          !this.isTrackingJobActive(documentId, jobId)
        ) {
          return;
        }
        if (
          job.scope_type !== "documents" ||
          job.targets.length !== 1 ||
          job.targets[0] !== target
        ) {
          if (this.activeDocumentId === documentId) {
            this.clearPollTimer();
          }
          this.commitDocumentState(documentId, {
            kind: "failed",
            documentId,
            message:
              "Reindex job state does not match requested scope or target.",
          });
          return;
        }
        if (isTerminalReindexStatus(job.status)) {
          this.applyTerminalJob(
            documentId,
            target,
            job,
            options.notifyTerminal,
          );
          return;
        }
        const timedOut = this.now() - startedAt >= this.maxPollDurationMs;
        this.commitDocumentState(documentId, {
          kind: "tracking",
          documentId,
          jobId,
          target,
          status: job.status === "running" ? "running" : "queued",
          startedAt,
          pollInFlight: false,
          pollingPaused: timedOut,
          pauseReason: timedOut ? "polling_deadline" : undefined,
          lastSnapshot: job,
        });
        if (!timedOut && this.activeDocumentId === documentId) {
          this.scheduleNextPoll(this.pollTimerToken, documentId);
        }
      } catch (err) {
        if (
          this.disposed ||
          gen !== this.runGeneration ||
          !this.isTrackingJobActive(documentId, jobId)
        ) {
          return;
        }
        if (
          err instanceof OpsBrainApiError &&
          (err.kind === "authentication" ||
            err.status === 401 ||
            err.status === 403 ||
            err.status === 404 ||
            err.kind === "contract")
        ) {
          if (this.activeDocumentId === documentId) {
            this.clearPollTimer();
          }
          const formatted = formatSubmitError(err);
          this.commitDocumentState(documentId, {
            kind: "failed",
            documentId,
            message: formatted.message,
            detail: formatted.detail,
          });
          return;
        }
        const message = err instanceof Error ? err.message : String(err);
        const prev = this.savedStatesByDoc.get(documentId);
        if (err instanceof OpsBrainApiError && err.kind === "timeout") {
          this.commitDocumentState(documentId, {
            kind: "tracking",
            documentId,
            jobId,
            target,
            status:
              prev?.kind === "tracking" ? prev.status : "queued",
            startedAt,
            pollInFlight: false,
            pollingPaused: true,
            pauseReason: "request_timeout",
            lastPollError: message,
            lastSnapshot:
              prev?.kind === "tracking" ? prev.lastSnapshot : undefined,
          });
          return;
        }
        if (
          prev?.kind === "tracking" &&
          prev.pauseReason === "status_fetch_failed"
        ) {
          this.commitDocumentState(documentId, {
            ...prev,
            pollInFlight: false,
            pollingPaused: true,
            pauseReason: "status_fetch_failed",
            lastPollError: message,
          });
          return;
        }
        const timedOut = this.now() - startedAt >= this.maxPollDurationMs;
        this.commitDocumentState(documentId, {
          kind: "tracking",
          documentId,
          jobId,
          target,
          status:
            prev?.kind === "tracking" ? prev.status : "queued",
          startedAt,
          pollInFlight: false,
          pollingPaused: timedOut,
          pauseReason: timedOut ? "polling_deadline" : undefined,
          lastPollError: message,
          lastSnapshot:
            prev?.kind === "tracking" ? prev.lastSnapshot : undefined,
        });
        if (!timedOut && this.activeDocumentId === documentId) {
          this.scheduleNextPoll(this.pollTimerToken, documentId);
        }
      } finally {
        this.inFlightPolls.delete(jobId);
      }
    })();

    this.inFlightPolls.set(jobId, run);
    await run;
  }

  private applyTerminalJob(
    documentId: string,
    target: ReindexTarget,
    job: ReindexJobStateResponse,
    notifyTerminal: boolean,
  ): void {
    if (this.activeDocumentId === documentId) {
      this.clearPollTimer();
    }
    if (job.status === "completed") {
      this.commitDocumentState(documentId, {
        kind: "completed",
        documentId,
        target,
        job,
      });
    } else if (job.status === "completed_with_errors") {
      this.commitDocumentState(documentId, {
        kind: "completed_with_errors",
        documentId,
        target,
        job,
      });
    } else {
      const firstFailure = job.failures[0];
      this.commitDocumentState(documentId, {
        kind: "failed",
        documentId,
        message: firstFailure?.message ?? "Reindex job failed.",
        detail: firstFailure ? `Code: ${firstFailure.code}` : undefined,
        job,
      });
    }
    if (notifyTerminal) {
      this.onJobTerminal?.(documentId, job);
    }
  }

  private commitDocumentState(
    documentId: string,
    next: ReindexControllerState,
  ): void {
    if (
      next.kind === "submitting" ||
      next.kind === "tracking" ||
      next.kind === "completed" ||
      next.kind === "completed_with_errors" ||
      next.kind === "failed"
    ) {
      this.savedStatesByDoc.set(documentId, next);
    } else if (next.kind === "idle") {
      this.savedStatesByDoc.delete(documentId);
    }

    if (this.activeDocumentId === documentId) {
      this.state = next;
      if (!this.disposed) {
        this.onStateChange(next);
      }
    }
  }

  private isTrackingJobActive(documentId: string, jobId: string): boolean {
    const current = this.savedStatesByDoc.get(documentId);
    return (
      current !== undefined &&
      current.kind === "tracking" &&
      current.jobId === jobId
    );
  }

  private clearPollTimer(): void {
    if (this.pollTimer !== null) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }
}
