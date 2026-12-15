import assert from "node:assert/strict";
import test from "node:test";

import {
  buildActiveNoteQueryRequest,
  buildQueryRequest,
  ContractValidationError,
  parseQueryResponse,
} from "../src/query-response.ts";

test("E03/E04: buildActiveNoteQueryRequest rejects blank question and missing document_id", () => {
  assert.throws(() =>
    buildActiveNoteQueryRequest({
      question: "   ",
      responseMode: "evidence_only",
      activeDocumentId: "doc-1",
    }),
  );

  assert.throws(() =>
    buildActiveNoteQueryRequest({
      question: "What happened?",
      responseMode: "evidence_only",
      activeDocumentId: "",
    }),
  );

  const req = buildActiveNoteQueryRequest({
    question: "  What happened?  ",
    responseMode: "answer",
    activeDocumentId: " doc-1 ",
  });
  assert.equal(req.question, "What happened?");
  assert.equal(req.context?.active_document_id, "doc-1");
  assert.equal(req.retrieval.strategy, "hybrid");
  assert.equal(req.retrieval.top_k, 5);
});

test("buildQueryRequest omits context when activeDocumentId is absent", () => {
  const globalReq = buildQueryRequest({
    question: "  What caused HTTP 504?  ",
    responseMode: "answer",
  });
  assert.equal(globalReq.question, "What caused HTTP 504?");
  assert.equal(globalReq.context, undefined);

  const scopedReq = buildQueryRequest({
    question: "What caused HTTP 504?",
    responseMode: "evidence_only",
    activeDocumentId: "  order-api-checkout-504  ",
  });
  assert.deepEqual(scopedReq.context, {
    active_document_id: "order-api-checkout-504",
  });
});

test("parseQueryResponse rejects answered response without answer text", () => {
  assert.throws(
    () =>
      parseQueryResponse({
        request_id: "req_1",
        query_id: "qry_1",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: null,
        citations: ["cit_1"],
        abstained: false,
        abstention_reason: null,
        evidence: [],
      }),
    ContractValidationError,
  );
});

test("parseQueryResponse parses answered response with generator_model", () => {
  const parsed = parseQueryResponse({
    request_id: "req_1",
    query_id: "qry_1",
    status: "answered",
    strategy_used: "hybrid",
    response_mode: "answer",
    answer: "Threshold is 85%. [cit_1]",
    citations: ["cit_1"],
    abstained: false,
    abstention_reason: null,
    evidence: [
      {
        citation_id: "cit_1",
        document_id: "order-api-pool-saturation-alert",
        document_version: 1,
        chunk_id: "chk_1",
        document_type: "alert",
        title: "Order API Alert",
        source_uri:
          "obsidian://gold-vault/order-api/alerts/order-api-pool-saturation-alert.md",
        excerpt: "Pool utilization exceeds 85%.",
      },
    ],
    configuration: {
      generator_model: "qwen2.5:7b",
    },
  });

  assert.equal(parsed.status, "answered");
  assert.equal(parsed.configuration?.generator_model, "qwen2.5:7b");
});

test("parseQueryResponse rejects inconsistent status/mode/abstained/evidence combinations", () => {
  const baseEvidence = [
    {
      citation_id: "cit_1",
      document_id: "doc-1",
      document_version: 1,
      chunk_id: "chk_1",
      document_type: "alert",
      title: "Doc 1",
      source_uri: "obsidian://gold-vault/doc-1.md",
      excerpt: "Excerpt",
    },
  ];

  // status=answered with abstained=true
  assert.throws(
    () =>
      parseQueryResponse({
        request_id: "req_1",
        query_id: "qry_1",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: "Answer [cit_1]",
        citations: ["cit_1"],
        abstained: true,
        abstention_reason: null,
        evidence: baseEvidence,
      }),
    ContractValidationError,
  );

  // status=answered with response_mode=evidence_only
  assert.throws(
    () =>
      parseQueryResponse({
        request_id: "req_1",
        query_id: "qry_1",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "evidence_only",
        answer: "Answer [cit_1]",
        citations: ["cit_1"],
        abstained: false,
        abstention_reason: null,
        evidence: baseEvidence,
      }),
    ContractValidationError,
  );

  // status=abstained with non-null answer and non-empty evidence
  assert.throws(
    () =>
      parseQueryResponse({
        request_id: "req_1",
        query_id: "qry_1",
        status: "abstained",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: "Unexpected answer",
        citations: [],
        abstained: true,
        abstention_reason: "insufficient_evidence",
        evidence: baseEvidence,
      }),
    ContractValidationError,
  );

  // status=evidence_returned with empty evidence or non-empty citations
  assert.throws(
    () =>
      parseQueryResponse({
        request_id: "req_1",
        query_id: "qry_1",
        status: "evidence_returned",
        strategy_used: "hybrid",
        response_mode: "evidence_only",
        answer: null,
        citations: ["cit_1"],
        abstained: false,
        abstention_reason: null,
        evidence: baseEvidence,
      }),
    ContractValidationError,
  );
});
