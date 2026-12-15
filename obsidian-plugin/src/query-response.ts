import type {
  EvidenceItem,
  QueryRequest,
  QueryResponse,
  QueryStatus,
  ResponseMode,
  RetrievalStrategy,
} from "./types";

export class ContractValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ContractValidationError";
  }
}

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

function readOptionalNullableString(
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

function parseEvidenceItem(raw: unknown, index: number): EvidenceItem {
  if (!isRecord(raw)) {
    throw new ContractValidationError(`evidence[${index}] must be an object`);
  }
  const documentVersion = raw.document_version;
  if (typeof documentVersion !== "number" || !Number.isFinite(documentVersion)) {
    throw new ContractValidationError(
      `evidence[${index}].document_version must be a number`,
    );
  }
  const excerpt = raw.excerpt;
  if (typeof excerpt !== "string") {
    throw new ContractValidationError(`evidence[${index}].excerpt must be a string`);
  }

  return {
    citation_id: readRequiredString(raw, "citation_id"),
    document_id: readRequiredString(raw, "document_id"),
    document_version: documentVersion,
    chunk_id: readRequiredString(raw, "chunk_id"),
    document_type: readRequiredString(raw, "document_type"),
    title: readRequiredString(raw, "title"),
    source_uri: readRequiredString(raw, "source_uri"),
    excerpt,
  };
}

const VALID_STATUSES: ReadonlySet<QueryStatus> = new Set([
  "answered",
  "evidence_returned",
  "abstained",
]);

const VALID_MODES: ReadonlySet<ResponseMode> = new Set([
  "evidence_only",
  "answer",
]);

/**
 * Validate and normalize an untrusted JSON payload from POST /api/v1/queries.
 */
export function parseQueryResponse(payload: unknown): QueryResponse {
  if (!isRecord(payload)) {
    throw new ContractValidationError("Query response must be a JSON object");
  }

  const status = payload.status;
  if (typeof status !== "string" || !VALID_STATUSES.has(status as QueryStatus)) {
    throw new ContractValidationError(`Invalid query status: ${String(status)}`);
  }

  const responseMode = payload.response_mode;
  if (
    typeof responseMode !== "string" ||
    !VALID_MODES.has(responseMode as ResponseMode)
  ) {
    throw new ContractValidationError(
      `Invalid response_mode: ${String(responseMode)}`,
    );
  }

  if (typeof payload.abstained !== "boolean") {
    throw new ContractValidationError('Field "abstained" must be a boolean');
  }

  if (!Array.isArray(payload.citations)) {
    throw new ContractValidationError('Field "citations" must be an array');
  }
  const citations = payload.citations.map((item, idx) => {
    if (typeof item !== "string" || item.trim().length === 0) {
      throw new ContractValidationError(`citations[${idx}] must be a non-empty string`);
    }
    return item;
  });

  if (!Array.isArray(payload.evidence)) {
    throw new ContractValidationError('Field "evidence" must be an array');
  }
  const evidence = payload.evidence.map((item, idx) => parseEvidenceItem(item, idx));

  const answer = readOptionalNullableString(payload, "answer");
  const abstentionReason = readOptionalNullableString(payload, "abstention_reason");

  if (status === "answered") {
    if (responseMode !== "answer") {
      throw new ContractValidationError(
        'Status "answered" requires response_mode="answer"',
      );
    }
    if (payload.abstained) {
      throw new ContractValidationError(
        'Status "answered" must have abstained=false',
      );
    }
    if (answer === null || answer.trim().length === 0) {
      throw new ContractValidationError(
        'Status "answered" must include non-empty "answer"',
      );
    }
    if (citations.length === 0) {
      throw new ContractValidationError(
        'Status "answered" must include at least one citation',
      );
    }
    if (evidence.length === 0) {
      throw new ContractValidationError(
        'Status "answered" must include non-empty evidence',
      );
    }
    if (abstentionReason !== null) {
      throw new ContractValidationError(
        'Status "answered" must have abstention_reason=null',
      );
    }
  } else if (status === "evidence_returned") {
    if (responseMode !== "evidence_only") {
      throw new ContractValidationError(
        'Status "evidence_returned" requires response_mode="evidence_only"',
      );
    }
    if (payload.abstained) {
      throw new ContractValidationError(
        'Status "evidence_returned" must have abstained=false',
      );
    }
    if (answer !== null) {
      throw new ContractValidationError(
        'Status "evidence_returned" must have answer=null',
      );
    }
    if (citations.length > 0) {
      throw new ContractValidationError(
        'Status "evidence_returned" must have empty citations',
      );
    }
    if (evidence.length === 0) {
      throw new ContractValidationError(
        'Status "evidence_returned" must include non-empty evidence',
      );
    }
    if (abstentionReason !== null) {
      throw new ContractValidationError(
        'Status "evidence_returned" must have abstention_reason=null',
      );
    }
  } else {
    if (!payload.abstained) {
      throw new ContractValidationError(
        'Status "abstained" must have abstained=true',
      );
    }
    if (answer !== null) {
      throw new ContractValidationError(
        'Status "abstained" must have answer=null',
      );
    }
    if (citations.length > 0) {
      throw new ContractValidationError(
        'Status "abstained" must have empty citations',
      );
    }
    if (evidence.length > 0) {
      throw new ContractValidationError(
        'Status "abstained" must have empty evidence',
      );
    }
    if (abstentionReason === null || abstentionReason.trim().length === 0) {
      throw new ContractValidationError(
        'Status "abstained" must include non-empty abstention_reason',
      );
    }
  }

  let configuration: QueryResponse["configuration"];
  if (isRecord(payload.configuration)) {
    const generatorModel = readOptionalNullableString(
      payload.configuration,
      "generator_model",
    );
    configuration = { generator_model: generatorModel };
  }

  return {
    request_id: readRequiredString(payload, "request_id"),
    query_id: readRequiredString(payload, "query_id"),
    status: status as QueryStatus,
    strategy_used: readRequiredString(payload, "strategy_used"),
    response_mode: responseMode as ResponseMode,
    answer,
    citations,
    abstained: payload.abstained,
    abstention_reason: abstentionReason,
    evidence,
    configuration,
  };
}

/**
 * Build a validated QueryRequest, attaching active_document_id context only when available.
 */
export function buildQueryRequest(params: {
  question: string;
  responseMode: ResponseMode;
  activeDocumentId?: string | null;
  strategy?: RetrievalStrategy;
  topK?: number;
}): QueryRequest {
  const question = params.question.trim();
  if (question.length === 0) {
    throw new Error("Question must not be empty.");
  }

  const activeDocumentId = params.activeDocumentId?.trim() ?? "";
  const request: QueryRequest = {
    question,
    response_mode: params.responseMode,
    retrieval: {
      strategy: params.strategy ?? "hybrid",
      top_k: params.topK ?? 5,
    },
  };
  if (activeDocumentId.length > 0) {
    request.context = { active_document_id: activeDocumentId };
  }
  return request;
}

/**
 * Build a validated QueryRequest for active-note queries.
 */
export function buildActiveNoteQueryRequest(params: {
  question: string;
  responseMode: ResponseMode;
  activeDocumentId: string | null | undefined;
  strategy?: RetrievalStrategy;
  topK?: number;
}): QueryRequest {
  const activeDocumentId = params.activeDocumentId?.trim() ?? "";
  if (activeDocumentId.length === 0) {
    throw new Error("Active note must define a valid document_id.");
  }

  return buildQueryRequest(params);
}
