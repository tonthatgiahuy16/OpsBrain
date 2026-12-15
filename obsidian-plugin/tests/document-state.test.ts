import assert from "node:assert/strict";
import test from "node:test";

import { parseDocumentStateResponse } from "../src/document-state.ts";
import { ContractValidationError } from "../src/query-response.ts";

test("parses valid ready document state response", () => {
  const res = parseDocumentStateResponse({
    request_id: "req_doc_1",
    document: {
      document_id: "order-api-pool-saturation-alert",
      document_type: "alert",
      title: "Order API Alert",
      document_status: "active",
      review_state: "approved",
      current_version: 2,
      retrieval_eligible: true,
      ineligibility_reasons: [],
      query_ready: true,
      index_status: "ready",
      latest_ingestion_job_id: "job_1",
    },
  });

  assert.equal(res.document.document_id, "order-api-pool-saturation-alert");
  assert.equal(res.document.query_ready, true);
  assert.equal(res.document.index_status, "ready");
});

test("parses valid pending non-ready document state response", () => {
  const res = parseDocumentStateResponse({
    request_id: "req_doc_2",
    document: {
      document_id: "doc-pending",
      document_type: "runbook",
      title: "Runbook",
      document_status: "active",
      review_state: "approved",
      current_version: 1,
      retrieval_eligible: true,
      ineligibility_reasons: [],
      query_ready: false,
      index_status: "pending",
      latest_ingestion_job_id: null,
    },
  });

  assert.equal(res.document.query_ready, false);
  assert.equal(res.document.index_status, "pending");
});

test("rejects inconsistent query_ready or invalid index_status", () => {
  assert.throws(
    () =>
      parseDocumentStateResponse({
        request_id: "req_bad_1",
        document: {
          document_id: "doc-1",
          document_type: "alert",
          title: "Alert",
          document_status: "active",
          review_state: "approved",
          current_version: 1,
          retrieval_eligible: true,
          ineligibility_reasons: [],
          query_ready: true,
          index_status: "pending",
          latest_ingestion_job_id: null,
        },
      }),
    ContractValidationError,
  );

  assert.throws(
    () =>
      parseDocumentStateResponse({
        request_id: "req_bad_2",
        document: {
          document_id: "doc-1",
          document_type: "alert",
          title: "Alert",
          document_status: "active",
          review_state: "approved",
          current_version: 1,
          retrieval_eligible: true,
          ineligibility_reasons: [],
          query_ready: false,
          index_status: "unknown_status",
          latest_ingestion_job_id: null,
        },
      }),
    ContractValidationError,
  );
});
