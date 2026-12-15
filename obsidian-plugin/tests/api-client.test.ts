import assert from "node:assert/strict";
import test from "node:test";

import {
  hasApiOriginChanged,
  OpsBrainApiClient,
  OpsBrainApiError,
} from "../src/api-client.ts";
import type { HttpRequest, HttpResponse } from "../src/api-client.ts";
import type { QueryRequest } from "../src/types.ts";

const SAMPLE_REQUEST: QueryRequest = {
  question: "At what pool utilization does the warning fire?",
  response_mode: "evidence_only",
  context: {
    active_document_id: "order-api-pool-saturation-alert",
  },
  retrieval: {
    strategy: "hybrid",
    top_k: 5,
  },
};

const SAMPLE_EVIDENCE_RESPONSE = {
  request_id: "req_123",
  query_id: "qry_123",
  status: "evidence_returned",
  strategy_used: "hybrid",
  response_mode: "evidence_only",
  answer: null,
  citations: [],
  abstained: false,
  abstention_reason: null,
  evidence: [
    {
      citation_id: "cit_1",
      document_id: "order-api-pool-saturation-alert",
      document_version: 1,
      chunk_id: "chk_1",
      document_type: "alert",
      title: "Order API DB Connection Pool Saturation",
      source_uri:
        "obsidian://gold-vault/order-api/alerts/order-api-pool-saturation-alert.md",
      excerpt: "Pool utilization exceeds 85%...",
    },
  ],
};

test("E01/E02/E05: sends valid POST /api/v1/queries and parses evidence_returned", async () => {
  let captured: HttpRequest | undefined;
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000/",
    token: "secret-token",
    transport: async (req) => {
      captured = req;
      return {
        status: 200,
        text: JSON.stringify(SAMPLE_EVIDENCE_RESPONSE),
      };
    },
  });

  const res = await client.query(SAMPLE_REQUEST);
  assert.equal(captured?.url, "http://127.0.0.1:8000/api/v1/queries");
  assert.equal(captured?.method, "POST");
  assert.equal(captured?.headers.Authorization, "Bearer secret-token");
  assert.deepEqual(JSON.parse(captured?.body ?? "{}"), SAMPLE_REQUEST);
  assert.equal(res.status, "evidence_returned");
  assert.equal(res.evidence.length, 1);
  assert.equal(res.evidence[0].citation_id, "cit_1");
});

test("E06: parses HTTP 200 abstained response", async () => {
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 200,
      text: JSON.stringify({
        request_id: "req_abs",
        query_id: "qry_abs",
        status: "abstained",
        strategy_used: "hybrid",
        response_mode: "evidence_only",
        answer: null,
        citations: [],
        abstained: true,
        abstention_reason: "no_eligible_evidence",
        evidence: [],
      }),
    }),
  });

  const res = await client.query(SAMPLE_REQUEST);
  assert.equal(res.status, "abstained");
  assert.equal(res.abstained, true);
  assert.equal(res.abstention_reason, "no_eligible_evidence");
});

test("E07-E11: maps HTTP 401/403/404/422/502/503 to structured OpsBrainApiError", async () => {
  const cases: Array<[number, string, string]> = [
    [401, "authentication_required", "authentication"],
    [403, "capability_denied", "permission"],
    [404, "document_not_found", "not_found"],
    [422, "validation_error", "validation"],
    [502, "generation_invalid", "unavailable"],
    [503, "retrieval_unavailable", "unavailable"],
  ];

  for (const [status, code, expectedKind] of cases) {
    const client = new OpsBrainApiClient({
      baseUrl: "http://127.0.0.1:8000",
      token: "secret-token",
      transport: async (): Promise<HttpResponse> => ({
        status,
        text: JSON.stringify({
          request_id: `req_${status}`,
          error: { code, message: "error" },
        }),
      }),
    });

    await assert.rejects(
      () => client.query(SAMPLE_REQUEST),
      (err: unknown) =>
        err instanceof OpsBrainApiError &&
        err.kind === expectedKind &&
        err.status === status &&
        err.code === code &&
        err.requestId === `req_${status}`,
    );
  }
});

test("E12: handles network errors and request timeouts", async () => {
  const networkClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => {
      throw new Error("ECONNREFUSED");
    },
  });

  await assert.rejects(
    () => networkClient.query(SAMPLE_REQUEST),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "network",
  );

  const slowClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: () => new Promise(() => {}),
  });

  await assert.rejects(
    () => slowClient.query(SAMPLE_REQUEST, { timeoutMs: 25 }),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "timeout",
  );
});

test("E13: rejects invalid JSON or contract violations", async () => {
  const badJsonClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({ status: 200, text: "{not-json" }),
  });

  await assert.rejects(
    () => badJsonClient.query(SAMPLE_REQUEST),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );

  const nullEvidenceClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 200,
      text: JSON.stringify({ ...SAMPLE_EVIDENCE_RESPONSE, evidence: null }),
    }),
  });

  await assert.rejects(
    () => nullEvidenceClient.query(SAMPLE_REQUEST),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );
});

test("rejects missing token before calling transport", async () => {
  let called = false;
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "   ",
    transport: async () => {
      called = true;
      return { status: 200, text: "{}" };
    },
  });

  await assert.rejects(
    () => client.query(SAMPLE_REQUEST),
    (err: unknown) =>
      err instanceof OpsBrainApiError && err.kind === "authentication",
  );
  assert.equal(called, false);
});

test("rejects response whose response_mode mismatches request.response_mode", async () => {
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 200,
      text: JSON.stringify({
        request_id: "req_mismatch",
        query_id: "qry_mismatch",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: "Threshold is 85%. [cit_1]",
        citations: ["cit_1"],
        abstained: false,
        abstention_reason: null,
        evidence: SAMPLE_EVIDENCE_RESPONSE.evidence,
      }),
    }),
  });

  await assert.rejects(
    () => client.query(SAMPLE_REQUEST),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );
});

test("getDocumentState fetches GET /api/v1/documents/{id} and maps 404", async () => {
  let capturedUrl = "";
  let capturedMethod = "";
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async (req) => {
      capturedUrl = req.url;
      capturedMethod = req.method;
      return {
        status: 200,
        text: JSON.stringify({
          request_id: "req_doc",
          document: {
            document_id: "order-api-pool-saturation-alert",
            document_type: "alert",
            title: "Alert",
            document_status: "active",
            review_state: "approved",
            current_version: 2,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: true,
            index_status: "ready",
            latest_ingestion_job_id: null,
          },
        }),
      };
    },
  });

  const res = await client.getDocumentState("order-api-pool-saturation-alert");
  assert.equal(capturedMethod, "GET");
  assert.equal(
    capturedUrl,
    "http://127.0.0.1:8000/api/v1/documents/order-api-pool-saturation-alert",
  );
  assert.equal(res.document.query_ready, true);

  const notFoundClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 404,
      text: JSON.stringify({ detail: "document_not_found" }),
    }),
  });

  await assert.rejects(
    () => notFoundClient.getDocumentState("missing-doc"),
    (err: unknown) =>
      err instanceof OpsBrainApiError &&
      err.kind === "not_found" &&
      err.status === 404,
  );

  const mismatchClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 200,
      text: JSON.stringify({
        request_id: "req_mismatch",
        document: {
          document_id: "different-doc",
          document_type: "alert",
          title: "Alert",
          document_status: "active",
          review_state: "approved",
          current_version: 1,
          retrieval_eligible: true,
          ineligibility_reasons: [],
          query_ready: true,
          index_status: "ready",
          latest_ingestion_job_id: null,
        },
      }),
    }),
  });

  await assert.rejects(
    () => mismatchClient.getDocumentState("requested-doc"),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );
});

test("hasApiOriginChanged detects scheme, host, or port changes", () => {
  assert.equal(
    hasApiOriginChanged("http://127.0.0.1:8000", "http://127.0.0.1:8000/"),
    false,
  );
  assert.equal(
    hasApiOriginChanged("http://127.0.0.1:8000/v1", "http://127.0.0.1:8000/v2"),
    false,
  );
  assert.equal(
    hasApiOriginChanged("https://old.invalid", "https://new.invalid"),
    true,
  );
  assert.equal(
    hasApiOriginChanged("http://127.0.0.1:8000", "http://127.0.0.1:18000"),
    true,
  );
  assert.equal(
    hasApiOriginChanged("http://127.0.0.1:8000", "https://127.0.0.1:8000"),
    true,
  );
});

test("R01/R04/R05/R08: createReindexJob sends POST /api/v1/reindex-jobs with Idempotency-Key and maps errors", async () => {
  let captured: HttpRequest | undefined;
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async (req) => {
      captured = req;
      return {
        status: 202,
        text: JSON.stringify({
          request_id: "req_r1",
          job_id: "job_123",
          status: "queued",
          scope_type: "documents",
          requested_document_count: 1,
          targets: ["chunks"],
          idempotency_replayed: false,
          status_url: "/api/v1/reindex-jobs/job_123",
        }),
      };
    },
  });

  const payload = {
    scope: { type: "documents" as const, document_ids: ["doc-1" ] as [string] },
    targets: ["chunks" as const] as ["chunks"],
    reason: "manual reindex",
  };
  const created = await client.createReindexJob(payload, "idem-key-1");
  assert.equal(captured?.url, "http://127.0.0.1:8000/api/v1/reindex-jobs");
  assert.equal(captured?.method, "POST");
  assert.equal(captured?.headers.Authorization, "Bearer secret-token");
  assert.equal(captured?.headers["Idempotency-Key"], "idem-key-1");
  assert.equal(created.job_id, "job_123");

  const missingTokenClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: " ",
    transport: async () => {
      throw new Error("should not call transport");
    },
  });
  await assert.rejects(
    () => missingTokenClient.createReindexJob(payload, "idem-key-1"),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "authentication",
  );

  for (const [status, code, kind] of [
    [403, "reindex_forbidden", "permission"],
    [404, "document_not_found", "not_found"],
    [409, "idempotency_conflict", "conflict"],
    [422, "invalid_target", "validation"],
    [503, "configuration_unavailable", "unavailable"],
  ] as const) {
    const errClient = new OpsBrainApiClient({
      baseUrl: "http://127.0.0.1:8000",
      token: "secret-token",
      transport: async () => ({
        status,
        text: JSON.stringify({ detail: code }),
      }),
    });
    await assert.rejects(
      () => errClient.createReindexJob(payload, "idem-key-1"),
      (err: unknown) =>
        err instanceof OpsBrainApiError &&
        err.kind === kind &&
        err.status === status &&
        err.code === code,
    );
  }
});

test("getReindexJob fetches GET /api/v1/reindex-jobs/{job_id} and rejects mismatched job_id", async () => {
  let captured: HttpRequest | undefined;
  const client = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async (req) => {
      captured = req;
      return {
        status: 200,
        text: JSON.stringify({
          request_id: "req_g1",
          job_id: "job_123",
          status: "completed",
          scope_type: "documents",
          targets: ["chunks"],
          configuration: null,
          summary: { requested: 1, rebuilt: 0, skipped: 1, failed: 0 },
          failures: [],
          submitted_at: null,
          started_at: null,
          completed_at: null,
        }),
      };
    },
  });

  const job = await client.getReindexJob("job_123");
  assert.equal(captured?.url, "http://127.0.0.1:8000/api/v1/reindex-jobs/job_123");
  assert.equal(captured?.method, "GET");
  assert.equal(job.summary.skipped, 1);

  const mismatchClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 200,
      text: JSON.stringify({
        request_id: "req_g2",
        job_id: "job_other",
        status: "queued",
        scope_type: "documents",
        targets: ["chunks"],
        configuration: null,
        summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
        failures: [],
        submitted_at: null,
        started_at: null,
        completed_at: null,
      }),
    }),
  });
  await assert.rejects(
    () => mismatchClient.getReindexJob("job_123"),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );

  const targetMismatchClient = new OpsBrainApiClient({
    baseUrl: "http://127.0.0.1:8000",
    token: "secret-token",
    transport: async () => ({
      status: 202,
      text: JSON.stringify({
        request_id: "req_tm",
        job_id: "job_123",
        status: "queued",
        scope_type: "documents",
        requested_document_count: 1,
        targets: ["chunks"],
        idempotency_replayed: false,
        status_url: "/api/v1/reindex-jobs/job_123",
      }),
    }),
  });
  await assert.rejects(
    () =>
      targetMismatchClient.createReindexJob(
        {
          scope: { type: "documents", document_ids: ["doc-1"] },
          targets: ["embeddings"],
          reason: "target mismatch",
        },
        "idem-key-2",
      ),
    (err: unknown) => err instanceof OpsBrainApiError && err.kind === "contract",
  );
});
