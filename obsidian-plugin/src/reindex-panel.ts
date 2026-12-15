import { setIcon } from "obsidian";

import type { ReindexControllerState } from "./reindex-controller.ts";
import { formatReindexSummaryLine, REINDEX_TARGETS } from "./reindex-job.ts";
import type { ReindexTarget } from "./types";

function formatElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

export interface RenderReindexPanelOptions {
  el: HTMLElement;
  state: ReindexControllerState;
  onUpdateDraft: (target: ReindexTarget, reason: string) => void;
  onSubmit: (target: ReindexTarget, reason: string) => void;
  onCancel: () => void;
  onRetry: () => void;
  onRefreshTracking: () => void;
  onStopTracking: () => void;
  onDismiss: () => void;
}

/**
 * Render the single-document reindex form, progress tracker, or terminal summary.
 */
export function renderReindexPanel(options: RenderReindexPanelOptions): void {
  const { el, state } = options;
  el.empty();

  if (state.kind === "idle") {
    return;
  }

  if (state.kind === "confirming") {
    const box = el.createDiv({
      cls: "opsbrain-status-box opsbrain-reindex-box opsbrain-reindex-form",
    });
    box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
    box.createEl("div", {
      cls: "opsbrain-label",
      text: `Reindex ${state.documentId}`,
    });

    const targetRow = box.createDiv({ cls: "opsbrain-field-row" });
    targetRow.createEl("label", {
      cls: "opsbrain-meta",
      text: "Target",
      attr: { for: "opsbrain-reindex-target" },
    });
    const select = targetRow.createEl("select", {
      cls: "opsbrain-select",
      attr: {
        id: "opsbrain-reindex-target",
      },
    });
    for (const target of REINDEX_TARGETS) {
      const opt = select.createEl("option", {
        value: target,
        text: target,
      });
      if (target === state.target) {
        opt.selected = true;
      }
    }

    const reasonRow = box.createDiv({ cls: "opsbrain-field-row" });
    reasonRow.createEl("label", {
      cls: "opsbrain-meta",
      text: "Reason",
      attr: { for: "opsbrain-reindex-reason" },
    });
    const reasonInput = reasonRow.createEl("input", {
      cls: "opsbrain-input",
      attr: {
        id: "opsbrain-reindex-reason",
        type: "text",
        placeholder: "Why is this document being reindexed?",
        "aria-describedby": "opsbrain-reindex-reason-help",
      },
    });
    reasonInput.value = state.reason;
    const helperEl = reasonRow.createEl("div", {
      cls: "opsbrain-meta opsbrain-helper-text",
      text: "Enter a reason to enable Submit.",
      attr: { id: "opsbrain-reindex-reason-help" },
    });

    const actions = box.createDiv({ cls: "opsbrain-mode-bar" });
    const cancelBtn = actions.createEl("button", { text: "Cancel" });
    cancelBtn.addEventListener("click", options.onCancel);

    const submitBtn = actions.createEl("button", {
      text: "Submit",
      cls: "mod-cta",
    });
    const syncSubmitDisabled = () => {
      const isEmpty = reasonInput.value.trim().length === 0;
      submitBtn.disabled = isEmpty;
      helperEl.toggleClass("opsbrain-hidden", !isEmpty);
    };
    syncSubmitDisabled();

    select.addEventListener("change", () => {
      options.onUpdateDraft(
        select.value as ReindexTarget,
        reasonInput.value,
      );
    });
    reasonInput.addEventListener("input", () => {
      syncSubmitDisabled();
      options.onUpdateDraft(
        select.value as ReindexTarget,
        reasonInput.value,
      );
    });
    submitBtn.addEventListener("click", () => {
      options.onSubmit(select.value as ReindexTarget, reasonInput.value);
    });
    return;
  }

  if (state.kind === "submitting") {
    const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-reindex-box" });
    box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
    const head = box.createDiv({
      cls: "opsbrain-inline-status",
      attr: { role: "status", "aria-live": "polite" },
    });
    const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, "clock");
    head.createSpan({ text: "Submitting reindex job..." });
    return;
  }

  if (state.kind === "tracking") {
    const isStatusFetchFailed = state.pauseReason === "status_fetch_failed";
    const isRequestTimeout = state.pauseReason === "request_timeout";
    const isStatusUnavailable = isStatusFetchFailed || isRequestTimeout;
    const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-reindex-box" });
    box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
    const head = box.createDiv({
      cls: "opsbrain-inline-status",
      attr: { role: "status", "aria-live": "polite" },
    });
    const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, isStatusUnavailable ? "alert-triangle" : "clock");
    head.createSpan({
      text: isStatusUnavailable
        ? `Reindex status temporarily unavailable (${state.target})`
        : state.status === "running"
          ? `Reindex running (${state.target})`
          : `Reindex queued (${state.target})`,
    });

    box.createEl("div", {
      cls: "opsbrain-meta",
      text: `Job: ${state.jobId}`,
    });
    if (!isStatusUnavailable) {
      box.createEl("div", {
        cls: "opsbrain-timer opsbrain-reindex-timer",
        text: formatElapsed(Date.now() - state.startedAt),
        attr: { "aria-hidden": "true", "aria-live": "off" },
      });
    }

    if (isStatusFetchFailed) {
      box.createEl("div", {
        cls: "opsbrain-meta",
        text: "Unable to load job details. Use Refresh to try again.",
      });
    } else if (isRequestTimeout) {
      box.createEl("div", {
        cls: "opsbrain-meta",
        text: "Status check timed out. Use Refresh to try again.",
      });
    } else if (state.pollingPaused) {
      box.createEl("div", {
        cls: "opsbrain-meta",
        text: "Auto-polling paused after 120s. Use Refresh to check status.",
      });
    }
    if (state.lastPollError) {
      box.createEl("div", {
        cls: "opsbrain-meta",
        text: `Last poll error: ${state.lastPollError}`,
      });
    }

    const actions = box.createDiv({ cls: "opsbrain-mode-bar" });
    const refreshBtn = actions.createEl("button", { text: "Refresh" });
    refreshBtn.disabled = state.pollInFlight;
    refreshBtn.addEventListener("click", options.onRefreshTracking);

    const stopBtn = actions.createEl("button", { text: "Stop tracking" });
    stopBtn.addEventListener("click", options.onStopTracking);
    return;
  }

  if (state.kind === "completed") {
    const isZeroVisible = state.job.summary.requested === 0;
    const box = el.createDiv({ cls: "opsbrain-status-box opsbrain-reindex-box" });
    box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
    const head = box.createDiv({
      cls: "opsbrain-inline-status",
      attr: { role: "status", "aria-live": "polite" },
    });
    const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, isZeroVisible ? "alert-triangle" : "check-circle");
    head.createSpan({
      text: isZeroVisible
        ? `Reindex status unavailable (${state.target})`
        : `Reindex completed (${state.target})`,
    });

    box.createEl("p", {
      text: formatReindexSummaryLine(state.job.summary),
    });
    const dismissBtn = box.createEl("button", { text: "Dismiss" });
    dismissBtn.addEventListener("click", options.onDismiss);
    return;
  }

  if (state.kind === "completed_with_errors") {
    const box = el.createDiv({
      cls: "opsbrain-status-box opsbrain-reindex-box opsbrain-error",
    });
    box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
    const head = box.createDiv({
      cls: "opsbrain-inline-status",
      attr: { role: "status", "aria-live": "polite" },
    });
    const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
    setIcon(iconEl, "alert-triangle");
    head.createSpan({ text: `Reindex completed with errors (${state.target})` });

    box.createEl("p", {
      text: formatReindexSummaryLine(state.job.summary),
    });
    if (state.job.failures.length > 0) {
      const list = box.createEl("ul", { cls: "opsbrain-failure-list" });
      for (const failure of state.job.failures) {
        const prefix = failure.document_id ? `${failure.document_id}: ` : "";
        list.createEl("li", {
          cls: "opsbrain-meta",
          text: `${prefix}${failure.message} (${failure.code})`,
        });
      }
    }
    const dismissBtn = box.createEl("button", { text: "Dismiss" });
    dismissBtn.addEventListener("click", options.onDismiss);
    return;
  }

  const box = el.createDiv({
    cls: "opsbrain-status-box opsbrain-reindex-box opsbrain-error",
  });
  box.createEl("div", { cls: "opsbrain-eyebrow", text: "Reindex job" });
  const head = box.createDiv({
    cls: "opsbrain-inline-status",
    attr: { role: "status", "aria-live": "polite" },
  });
  const iconEl = head.createSpan({ cls: "opsbrain-badge-icon" });
  setIcon(iconEl, "x-circle");
  head.createSpan({ text: "Reindex failed" });
  box.createEl("p", { text: state.message });
  if (state.detail) {
    box.createEl("div", { cls: "opsbrain-meta", text: state.detail });
  }
  const actions = box.createDiv({ cls: "opsbrain-mode-bar" });
  if (state.retrySnapshot) {
    const retryBtn = actions.createEl("button", {
      text: "Safe retry",
      cls: "mod-cta",
    });
    retryBtn.addEventListener("click", options.onRetry);
  }
  const dismissBtn = actions.createEl("button", { text: "Dismiss" });
  dismissBtn.addEventListener("click", options.onDismiss);
}
