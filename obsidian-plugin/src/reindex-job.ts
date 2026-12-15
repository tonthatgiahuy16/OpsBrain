import { ContractValidationError } from "./query-response.ts";
import type {
  ReindexJobConfiguration,
  ReindexJobCreateResponse,
  ReindexJobFailure,
  ReindexJobStateResponse,
  ReindexJobStatus,
  ReindexJobSummary,
  ReindexRequest,
  ReindexTarget,
} from "./types";

export const REINDEX_TARGETS: readonly ReindexTarget[] = [
  "chunks",
  "embeddings",
  "full_text",
  "relationships",
];

const VALID_TARGETS: ReadonlySet<ReindexTarget> = new Set(REINDEX_TARGETS);

const VALID_JOB_STATUSES: ReadonlySet<ReindexJobStatus> = new Set([
  "queued",
  "running",
  "completed",
  "completed_with_errors",
  "failed",
]);

const TERMINAL_JOB_STATUSES: ReadonlySet<ReindexJobStatus> = new Set([
  "completed",
  "completed_with_errors",
  "failed",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readRequiredString(obj: Record<string, unknown>, key: string): string {
  const value = obj[key];
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new ContractValidationError(`Missing or invalid string field "${key}"`);
  }
  return value;
}

function readNullableString(
  obj: Record<string, unknown>,
  key: string,
): string | null {
  const value = obj[key];
  if (value === undefined || value === null) {
    return null;
  }
  if (typeof value !== "string") {
    throw new ContractValidationError(`Field "${key}" must be a string or null`);
  }
  return value;
}

function readNonNegativeInt(obj: Record<string, unknown>, key: string): number {
  const value = obj[key];
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 0
  ) {
    throw new ContractValidationError(
      `Field "${key}" must be a non-negative integer`,
    );
  }
  return value;
}

function readJobStatus(obj: Record<string, unknown>): ReindexJobStatus {
  const value = obj.status;
  if (
    typeof value !== "string" ||
    !VALID_JOB_STATUSES.has(value as ReindexJobStatus)
  ) {
    throw new ContractValidationError(
      `Invalid reindex job status: ${String(value)}`,
    );
  }
  return value as ReindexJobStatus;
}

function readTargets(
  obj: Record<string, unknown>,
  options?: { requireSingle?: boolean },
): ReindexTarget[] {
  const raw = obj.targets;
  if (!Array.isArray(raw) || raw.length === 0) {
    throw new ContractValidationError(
      'Field "targets" must be a non-empty array',
    );
  }
  if (options?.requireSingle && raw.length !== 1) {
    throw new ContractValidationError(
      'Field "targets" must contain exactly one target',
    );
  }
  return raw.map((item, idx) => {
    if (typeof item !== "string" || !isValidReindexTarget(item)) {
      throw new ContractValidationError(
        `Invalid targets[${idx}]: ${String(item)}`,
      );
    }
    return item;
  });
}

function readConfiguration(
  raw: unknown,
): ReindexJobConfiguration | null {
  if (raw === undefined || raw === null) {
    return null;
  }
  if (!isRecord(raw)) {
    throw new ContractValidationError('Field "configuration" must be an object or null');
  }
  const chunkingVersion = readRequiredString(raw, "chunking_version");
  const embeddingModel = readNullableString(raw, "embedding_model");
  const embeddingModelRevision = readNullableString(
    raw,
    "embedding_model_revision",
  );
  const rawDims = raw.embedding_dimensions;
  let embeddingDimensions: number | null = null;
  if (rawDims !== undefined && rawDims !== null) {
    if (typeof rawDims !== "number" || !Number.isInteger(rawDims) || rawDims <= 0) {
      throw new ContractValidationError(
        'Field "configuration.embedding_dimensions" must be a positive integer or null',
      );
    }
    embeddingDimensions = rawDims;
  }
  return {
    chunking_version: chunkingVersion,
    embedding_model: embeddingModel,
    embedding_model_revision: embeddingModelRevision,
    embedding_dimensions: embeddingDimensions,
  };
}

function readFailures(raw: unknown): ReindexJobFailure[] {
  if (!Array.isArray(raw)) {
    throw new ContractValidationError('Field "failures" must be an array');
  }
  return raw.map((item, idx) => {
    if (!isRecord(item)) {
      throw new ContractValidationError(`failures[${idx}] must be an object`);
    }
    const documentId = readNullableString(item, "document_id");
    const code = readRequiredString(item, "code");
    const message = readRequiredString(item, "message");
    return { document_id: documentId, code, message };
  });
}

/**
 * Return true when a string is one of the single-target reindex targets supported by the API.
 */
export function isValidReindexTarget(value: string): value is ReindexTarget {
  return VALID_TARGETS.has(value as ReindexTarget);
}

/**
 * Return true when a reindex job status is terminal and requires no further polling.
 */
export function isTerminalReindexStatus(status: ReindexJobStatus): boolean {
  return TERMINAL_JOB_STATUSES.has(status);
}

/**
 * Generate a fresh UUID v4 idempotency key for a new reindex submission.
 */
export function createIdempotencyKey(): string {
  return crypto.randomUUID();
}

/**
 * Build and validate a single-document reindex request payload.
 */
export function buildSingleDocumentReindexRequest(options: {
  documentId: string | null | undefined;
  target: ReindexTarget;
  reason: string;
  configurationId?: string;
}): ReindexRequest {
  const documentId = options.documentId?.trim() ?? "";
  if (documentId.length === 0) {
    throw new ContractValidationError("Active note is missing a document_id.");
  }
  if (!isValidReindexTarget(options.target)) {
    throw new ContractValidationError(
      `Unsupported reindex target: ${String(options.target)}`,
    );
  }
  const reason = options.reason.trim();
  if (reason.length === 0) {
    throw new ContractValidationError("Reindex reason must not be empty.");
  }

  const request: ReindexRequest = {
    scope: {
      type: "documents",
      document_ids: [documentId],
    },
    targets: [options.target],
    reason,
  };
  if (options.configurationId && options.configurationId.trim().length > 0) {
    request.configuration_id = options.configurationId.trim();
  }
  return request;
}

/**
 * Validate and normalize an untrusted JSON payload from POST /api/v1/reindex-jobs.
 */
export function parseReindexJobCreateResponse(
  payload: unknown,
): ReindexJobCreateResponse {
  if (!isRecord(payload)) {
    throw new ContractValidationError(
      "Reindex job create response must be a JSON object",
    );
  }
  const requestId = readRequiredString(payload, "request_id");
  const jobId = readRequiredString(payload, "job_id");
  const status = readJobStatus(payload);
  const scopeType = readRequiredString(payload, "scope_type");
  const requestedDocumentCount = readNonNegativeInt(
    payload,
    "requested_document_count",
  );
  const targets = readTargets(payload, { requireSingle: true });
  if (typeof payload.idempotency_replayed !== "boolean") {
    throw new ContractValidationError(
      'Field "idempotency_replayed" must be a boolean',
    );
  }
  const statusUrl = readRequiredString(payload, "status_url");

  return {
    request_id: requestId,
    job_id: jobId,
    status,
    scope_type: scopeType,
    requested_document_count: requestedDocumentCount,
    targets,
    idempotency_replayed: payload.idempotency_replayed,
    status_url: statusUrl,
  };
}

/**
 * Validate and normalize an untrusted JSON payload from GET /api/v1/reindex-jobs/{job_id}.
 */
export function parseReindexJobStateResponse(
  payload: unknown,
): ReindexJobStateResponse {
  if (!isRecord(payload)) {
    throw new ContractValidationError(
      "Reindex job state response must be a JSON object",
    );
  }
  const requestId = readRequiredString(payload, "request_id");
  const jobId = readRequiredString(payload, "job_id");
  const status = readJobStatus(payload);
  const scopeType = readRequiredString(payload, "scope_type");
  const targets = readTargets(payload);
  const configuration = readConfiguration(payload.configuration);

  if (!isRecord(payload.summary)) {
    throw new ContractValidationError('Field "summary" must be an object');
  }
  const summary: ReindexJobSummary = {
    requested: readNonNegativeInt(payload.summary, "requested"),
    rebuilt: readNonNegativeInt(payload.summary, "rebuilt"),
    skipped: readNonNegativeInt(payload.summary, "skipped"),
    failed: readNonNegativeInt(payload.summary, "failed"),
  };
  const processed = summary.rebuilt + summary.skipped + summary.failed;
  if (processed > summary.requested) {
    throw new ContractValidationError(
      "Inconsistent reindex job summary: item counts exceed requested",
    );
  }

  const failures = readFailures(payload.failures);
  if (summary.failed !== failures.length) {
    throw new ContractValidationError(
      "Inconsistent reindex job summary: failed count does not match failures length",
    );
  }

  if (status === "completed") {
    if (processed !== summary.requested || summary.failed !== 0) {
      throw new ContractValidationError(
        "Inconsistent reindex job summary for completed status",
      );
    }
  } else if (status === "completed_with_errors") {
    if (
      processed !== summary.requested ||
      summary.failed === 0 ||
      summary.rebuilt + summary.skipped === 0
    ) {
      throw new ContractValidationError(
        "Inconsistent reindex job summary for completed_with_errors status",
      );
    }
  } else if (status === "failed") {
    if (
      summary.requested === 0 ||
      summary.failed !== summary.requested ||
      summary.rebuilt !== 0 ||
      summary.skipped !== 0
    ) {
      throw new ContractValidationError(
        "Inconsistent reindex job summary for failed status",
      );
    }
  }

  return {
    request_id: requestId,
    job_id: jobId,
    status,
    scope_type: scopeType,
    targets,
    configuration,
    summary,
    failures,
    submitted_at: readNullableString(payload, "submitted_at"),
    started_at: readNullableString(payload, "started_at"),
    completed_at: readNullableString(payload, "completed_at"),
  };
}

/**
 * Format a neutral, accurate summary string that never misreports skipped or zero-item jobs as rebuilt.
 */
export function formatReindexSummaryLine(summary: ReindexJobSummary): string {
  if (summary.requested === 0) {
    return "0 visible items (no accessible item details)";
  }
  const parts: string[] = [];
  if (summary.rebuilt > 0) {
    parts.push(`${summary.rebuilt} rebuilt`);
  }
  if (summary.skipped > 0) {
    parts.push(`${summary.skipped} skipped`);
  }
  if (summary.failed > 0) {
    parts.push(`${summary.failed} failed`);
  }
  if (parts.length === 0) {
    return `${summary.requested} pending`;
  }
  return `${parts.join(" · ")} (of ${summary.requested})`;
}
