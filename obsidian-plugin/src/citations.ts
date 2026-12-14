import { ContractValidationError } from "./query-response.ts";
import type { EvidenceItem, QueryResponse } from "./types";

export interface ResolvedAnswerCitations {
  answer: string;
  sources: EvidenceItem[];
}

const CITATION_TOKEN_RE = /\[(cit_\d+)\]/g;

/**
 * Extract unique citation IDs (e.g., "cit_1") referenced in an answer string.
 */
export function extractCitationsFromAnswer(answer: string): string[] {
  const seen = new Set<string>();
  const found: string[] = [];
  for (const match of answer.matchAll(CITATION_TOKEN_RE)) {
    const id = match[1];
    if (!seen.has(id)) {
      seen.add(id);
      found.push(id);
    }
  }
  return found;
}

/**
 * Build a Map<citation_id, EvidenceItem> and reject duplicate citation_ids.
 */
export function indexEvidenceByCitationId(
  evidence: readonly EvidenceItem[],
): Map<string, EvidenceItem> {
  const byId = new Map<string, EvidenceItem>();
  for (const item of evidence) {
    if (byId.has(item.citation_id)) {
      throw new ContractValidationError(
        `Duplicate citation_id "${item.citation_id}" in evidence`,
      );
    }
    byId.set(item.citation_id, item);
  }
  return byId;
}

/**
 * Validate and resolve citations for an answered QueryResponse without guessing or substituting sources.
 */
export function resolveAnswerCitations(
  response: QueryResponse,
): ResolvedAnswerCitations {
  if (response.status !== "answered" || response.answer === null) {
    throw new ContractValidationError(
      "resolveAnswerCitations requires an answered response",
    );
  }

  if (response.citations.length === 0) {
    throw new ContractValidationError(
      "Answered response must declare at least one citation",
    );
  }
  if (response.evidence.length === 0) {
    throw new ContractValidationError(
      "Answered response must include supporting evidence",
    );
  }

  const evidenceById = indexEvidenceByCitationId(response.evidence);
  const declaredUnique = new Set<string>();
  for (const citationId of response.citations) {
    if (declaredUnique.has(citationId)) {
      throw new ContractValidationError(
        `Duplicate citation "${citationId}" in declared citations`,
      );
    }
    declaredUnique.add(citationId);
  }

  const inlineCitations = extractCitationsFromAnswer(response.answer);
  if (inlineCitations.length === 0) {
    throw new ContractValidationError(
      "Answer text must contain at least one inline citation marker",
    );
  }
  if (
    inlineCitations.length !== response.citations.length ||
    inlineCitations.some((id, idx) => id !== response.citations[idx])
  ) {
    throw new ContractValidationError(
      "Declared citations must match unique inline citation markers in order of appearance",
    );
  }

  const sources: EvidenceItem[] = [];
  for (const citationId of response.citations) {
    const item = evidenceById.get(citationId);
    if (!item) {
      throw new ContractValidationError(
        `Citation "${citationId}" does not exist in evidence`,
      );
    }
    sources.push(item);
  }

  return {
    answer: response.answer,
    sources,
  };
}
