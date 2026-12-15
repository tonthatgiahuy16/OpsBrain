import { ContractValidationError } from "./query-response.ts";
import type { DocumentIndexStatus, DocumentStateResponse } from "./types";

const VALID_INDEX_STATUSES: ReadonlySet<DocumentIndexStatus> = new Set([
  "not_eligible",
  "pending",
  "ready",
  "stale",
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

/**
 * Validate and normalize an untrusted JSON payload from GET /api/v1/documents/{document_id}.
 */
export function parseDocumentStateResponse(
  payload: unknown,
): DocumentStateResponse {
  if (!isRecord(payload)) {
    throw new ContractValidationError(
      "Document state response must be a JSON object",
    );
  }
  const requestId = readRequiredString(payload, "request_id");
  if (!isRecord(payload.document)) {
    throw new ContractValidationError('Field "document" must be an object');
  }
  const doc = payload.document;

  const currentVersion = doc.current_version;
  if (typeof currentVersion !== "number" || !Number.isFinite(currentVersion)) {
    throw new ContractValidationError(
      'Field "document.current_version" must be a number',
    );
  }
  if (typeof doc.retrieval_eligible !== "boolean") {
    throw new ContractValidationError(
      'Field "document.retrieval_eligible" must be a boolean',
    );
  }
  if (typeof doc.query_ready !== "boolean") {
    throw new ContractValidationError(
      'Field "document.query_ready" must be a boolean',
    );
  }
  if (!Array.isArray(doc.ineligibility_reasons)) {
    throw new ContractValidationError(
      'Field "document.ineligibility_reasons" must be an array',
    );
  }
  const reasons = doc.ineligibility_reasons.map((item, idx) => {
    if (typeof item !== "string") {
      throw new ContractValidationError(
        `document.ineligibility_reasons[${idx}] must be a string`,
      );
    }
    return item;
  });

  const indexStatus = doc.index_status;
  if (
    typeof indexStatus !== "string" ||
    !VALID_INDEX_STATUSES.has(indexStatus as DocumentIndexStatus)
  ) {
    throw new ContractValidationError(
      `Invalid document.index_status: ${String(indexStatus)}`,
    );
  }

  const expectedQueryReady =
    doc.retrieval_eligible && indexStatus === "ready";
  if (doc.query_ready !== expectedQueryReady) {
    throw new ContractValidationError(
      'Inconsistent "document.query_ready" relative to retrieval_eligible and index_status',
    );
  }

  return {
    request_id: requestId,
    document: {
      document_id: readRequiredString(doc, "document_id"),
      document_type: readRequiredString(doc, "document_type"),
      title: readRequiredString(doc, "title"),
      document_status: readRequiredString(doc, "document_status"),
      review_state: readRequiredString(doc, "review_state"),
      current_version: currentVersion,
      retrieval_eligible: doc.retrieval_eligible,
      ineligibility_reasons: reasons,
      query_ready: doc.query_ready,
      index_status: indexStatus as DocumentIndexStatus,
      latest_ingestion_job_id: readOptionalNullableString(
        doc,
        "latest_ingestion_job_id",
      ),
    },
  };
}
