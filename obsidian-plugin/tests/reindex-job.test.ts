import assert from "node:assert/strict";
import test from "node:test";

import { ContractValidationError } from "../src/query-response.ts";
import {
  buildSingleDocumentReindexRequest,
  formatReindexSummaryLine,
  isTerminalReindexStatus,
  parseReindexJobCreateResponse,
  parseReindexJobStateResponse,
} from "../src/reindex-job.ts";

test("R01/R02/R03: buildSingleDocumentReindexRequest validates document_id, target, and reason", () => {
  const req = buildSingleDocumentReindexRequest({
    documentId: "  order-api-runbook  ",
    target: "chunks",
    reason: "  manual refresh after edit  ",
  });
  assert.deepEqual(req, {
    scope: { type: "documents", document_ids: ["order-api-runbook"] },
    targets: ["chunks"],
    reason: "manual refresh after edit",
  });

  assert.throws(
    () =>
      buildSingleDocumentReindexRequest({
        documentId: "   ",
        target: "chunks",
        reason: "refresh",
      }),
    ContractValidationError,
  );
  assert.throws(
    () =>
      buildSingleDocumentReindexRequest({
        documentId: "doc-1",
        target: "chunks",
        reason: "   ",
      }),
    ContractValidationError,
  );
  assert.throws(
    () =>
      buildSingleDocumentReindexRequest({
        documentId: "doc-1",
        target: "invalid_target" as "chunks",
        reason: "refresh",
      }),
    ContractValidationError,
  );
});

test("parseReindexJobCreateResponse parses valid 202 payload and rejects multi-target", () => {
  const parsed = parseReindexJobCreateResponse({
    request_id: "req_1",
    job_id: "job_1",
    status: "queued",
    scope_type: "documents",
    requested_document_count: 1,
    targets: ["embeddings"],
    idempotency_replayed: false,
    status_url: "/api/v1/reindex-jobs/job_1",
  });
  assert.equal(parsed.job_id, "job_1");
  assert.equal(parsed.status, "queued");
  assert.equal(parsed.idempotency_replayed, false);

  assert.throws(
    () =>
      parseReindexJobCreateResponse({
        request_id: "req_1",
        job_id: "job_1",
        status: "queued",
        scope_type: "documents",
        requested_document_count: 1,
        targets: ["chunks", "embeddings"],
        idempotency_replayed: false,
        status_url: "/api/v1/reindex-jobs/job_1",
      }),
    ContractValidationError,
  );
});

test("parseReindexJobStateResponse validates summary invariants and failure entries", () => {
  const parsed = parseReindexJobStateResponse({
    request_id: "req_2",
    job_id: "job_1",
    status: "failed",
    scope_type: "documents",
    targets: ["chunks"],
    configuration: {
      chunking_version: "v1",
      embedding_model: "nomic-embed-text",
      embedding_model_revision: null,
      embedding_dimensions: 768,
    },
    summary: {
      requested: 1,
      rebuilt: 0,
      skipped: 0,
      failed: 1,
    },
    failures: [
      {
        document_id: "doc-1",
        code: "embedding_failed",
        message: "Embedding service unavailable.",
      },
    ],
    submitted_at: "2026-12-15T10:00:00Z",
    started_at: "2026-12-15T10:00:01Z",
    completed_at: "2026-12-15T10:00:02Z",
  });
  assert.equal(parsed.status, "failed");
  assert.equal(parsed.failures.length, 1);

  const zeroCompleted = parseReindexJobStateResponse({
    request_id: "req_zero",
    job_id: "job_1",
    status: "completed",
    scope_type: "documents",
    targets: ["chunks"],
    configuration: null,
    summary: { requested: 0, rebuilt: 0, skipped: 0, failed: 0 },
    failures: [],
    submitted_at: null,
    started_at: null,
    completed_at: null,
  });
  assert.equal(zeroCompleted.summary.requested, 0);

  for (const invalidPayload of [
    {
      request_id: "req_2",
      job_id: "job_1",
      status: "completed",
      scope_type: "documents",
      targets: ["chunks"],
      configuration: null,
      summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
      failures: [],
      submitted_at: null,
      started_at: null,
      completed_at: null,
    },
    {
      request_id: "req_2",
      job_id: "job_1",
      status: "completed_with_errors",
      scope_type: "documents",
      targets: ["chunks"],
      configuration: null,
      summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 1 },
      failures: [{ document_id: "doc-1", code: "err", message: "failed" }],
      submitted_at: null,
      started_at: null,
      completed_at: null,
    },
    {
      request_id: "req_2",
      job_id: "job_1",
      status: "failed",
      scope_type: "documents",
      targets: ["chunks"],
      configuration: null,
      summary: { requested: 0, rebuilt: 0, skipped: 0, failed: 0 },
      failures: [],
      submitted_at: null,
      started_at: null,
      completed_at: null,
    },
  ]) {
    assert.throws(
      () => parseReindexJobStateResponse(invalidPayload),
      ContractValidationError,
    );
  }
});

test("isTerminalReindexStatus and formatReindexSummaryLine handle skipped and zero-visible-item states", () => {
  assert.equal(isTerminalReindexStatus("queued"), false);
  assert.equal(isTerminalReindexStatus("running"), false);
  assert.equal(isTerminalReindexStatus("completed"), true);
  assert.equal(isTerminalReindexStatus("completed_with_errors"), true);
  assert.equal(isTerminalReindexStatus("failed"), true);

  assert.equal(
    formatReindexSummaryLine({ requested: 1, rebuilt: 0, skipped: 1, failed: 0 }),
    "1 skipped (of 1)",
  );
  assert.equal(
    formatReindexSummaryLine({ requested: 0, rebuilt: 0, skipped: 0, failed: 0 }),
    "0 visible items (no accessible item details)",
  );
  assert.equal(
    formatReindexSummaryLine({ requested: 1, rebuilt: 1, skipped: 0, failed: 0 }),
    "1 rebuilt (of 1)",
  );
});
