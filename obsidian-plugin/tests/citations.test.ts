import assert from "node:assert/strict";
import test from "node:test";

import { resolveAnswerCitations } from "../src/citations.ts";
import { ContractValidationError } from "../src/query-response.ts";
import type { EvidenceItem, QueryResponse } from "../src/types.ts";

function makeEvidence(id: string, docId: string): EvidenceItem {
  return {
    citation_id: id,
    document_id: docId,
    document_version: 1,
    chunk_id: `chk_${id}`,
    document_type: "alert",
    title: `Title ${docId}`,
    source_uri: `obsidian://gold-vault/order-api/${docId}.md`,
    excerpt: `Excerpt for ${docId}`,
  };
}

function makeAnsweredResponse(overrides: Partial<QueryResponse>): QueryResponse {
  return {
    request_id: "req_1",
    query_id: "qry_1",
    status: "answered",
    strategy_used: "hybrid",
    response_mode: "answer",
    answer: "Answer text [cit_1]",
    citations: ["cit_1"],
    abstained: false,
    abstention_reason: null,
    evidence: [makeEvidence("cit_1", "doc-1")],
    ...overrides,
  };
}

test("A01/A02/A03: maps single, multiple, and non-contiguous citations accurately", () => {
  const response = makeAnsweredResponse({
    answer: "Deployment changed pool size [cit_2]. Warning fires at 85% [cit_4].",
    citations: ["cit_2", "cit_4"],
    evidence: [
      makeEvidence("cit_1", "incident"),
      makeEvidence("cit_2", "deployment"),
      makeEvidence("cit_3", "runbook"),
      makeEvidence("cit_4", "alert"),
    ],
  });

  const resolved = resolveAnswerCitations(response);
  assert.deepEqual(
    resolved.sources.map((s) => s.document_id),
    ["deployment", "alert"],
  );
});

test("A04: deduplicates repeated inline markers when citations list is unique", () => {
  const response = makeAnsweredResponse({
    answer: "First [cit_1]. Second [cit_1].",
    citations: ["cit_1"],
    evidence: [makeEvidence("cit_1", "alert")],
  });

  const resolved = resolveAnswerCitations(response);
  assert.equal(resolved.sources.length, 1);
});

test("rejects answered response with no citations or empty evidence", () => {
  const noCitations = makeAnsweredResponse({
    answer: "The timeout is 15 seconds.",
    citations: [],
    evidence: [],
  });

  assert.throws(
    () => resolveAnswerCitations(noCitations),
    ContractValidationError,
  );
});

test("rejects answer without inline marker when citations are declared", () => {
  const noMarker = makeAnsweredResponse({
    answer: "The timeout is 15 seconds.",
    citations: ["cit_1"],
    evidence: [makeEvidence("cit_1", "alert")],
  });

  assert.throws(
    () => resolveAnswerCitations(noMarker),
    ContractValidationError,
  );
});

test("rejects declared citation missing from answer text", () => {
  const extraDeclared = makeAnsweredResponse({
    answer: "Fact A [cit_1].",
    citations: ["cit_1", "cit_2"],
    evidence: [makeEvidence("cit_1", "alert"), makeEvidence("cit_2", "runbook")],
  });

  assert.throws(
    () => resolveAnswerCitations(extraDeclared),
    ContractValidationError,
  );
});

test("rejects citations declared out of inline appearance order", () => {
  const wrongOrder = makeAnsweredResponse({
    answer: "First [cit_2], then [cit_1].",
    citations: ["cit_1", "cit_2"],
    evidence: [makeEvidence("cit_1", "alert"), makeEvidence("cit_2", "runbook")],
  });

  assert.throws(
    () => resolveAnswerCitations(wrongOrder),
    ContractValidationError,
  );
});

test("rejects duplicate entries in declared citations array", () => {
  const duplicateDeclared = makeAnsweredResponse({
    answer: "First [cit_1]. Second [cit_1].",
    citations: ["cit_1", "cit_1"],
    evidence: [makeEvidence("cit_1", "alert")],
  });

  assert.throws(
    () => resolveAnswerCitations(duplicateDeclared),
    ContractValidationError,
  );
});

test("A05: rejects unknown citation without substituting", () => {
  const response = makeAnsweredResponse({
    answer: "Timeout was 15s [cit_99].",
    citations: ["cit_99"],
    evidence: [makeEvidence("cit_1", "alert")],
  });

  assert.throws(
    () => resolveAnswerCitations(response),
    ContractValidationError,
  );
});

test("rejects undeclared inline citation in answer", () => {
  const response = makeAnsweredResponse({
    answer: "Fact A [cit_1] and Fact B [cit_2].",
    citations: ["cit_1"],
    evidence: [
      makeEvidence("cit_1", "alert"),
      makeEvidence("cit_2", "runbook"),
    ],
  });

  assert.throws(
    () => resolveAnswerCitations(response),
    ContractValidationError,
  );
});

test("A06: rejects duplicate citation_id in evidence", () => {
  const response = makeAnsweredResponse({
    answer: "Fact [cit_1].",
    citations: ["cit_1"],
    evidence: [
      makeEvidence("cit_1", "doc-a"),
      makeEvidence("cit_1", "doc-b"),
    ],
  });

  assert.throws(
    () => resolveAnswerCitations(response),
    ContractValidationError,
  );
});
