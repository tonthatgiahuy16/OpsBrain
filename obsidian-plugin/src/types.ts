export type ResponseMode = "evidence_only" | "answer";

export type RetrievalStrategy = "auto" | "vector" | "hybrid" | "hybrid_graph";

export interface QueryRequest {
  question: string;
  response_mode: ResponseMode;
  context?: {
    active_document_id: string;
  };
  retrieval: {
    strategy: RetrievalStrategy;
    top_k: number;
  };
}

export interface EvidenceScores {
  vector: number | null;
  full_text: number | null;
  rrf: number | null;
}

export interface RelationshipPathEntry {
  from_document_id: string;
  relationship_type: string;
  to_document_id: string;
  depth: number;
}

export interface EvidenceItem {
  citation_id: string;
  document_id: string;
  document_version: number;
  chunk_id: string;
  document_type: string;
  title: string;
  source_uri: string;
  excerpt: string;
  scores?: EvidenceScores;
  relationship_path?: RelationshipPathEntry[];
}

export type QueryStatus = "answered" | "evidence_returned" | "abstained";

export interface QueryConfigurationSummary {
  generator_model?: string | null;
}

export interface QueryResponse {
  request_id: string;
  query_id: string;
  status: QueryStatus;
  strategy_used: string;
  response_mode: ResponseMode;
  answer: string | null;
  citations: string[];
  abstained: boolean;
  abstention_reason: string | null;
  evidence: EvidenceItem[];
  configuration?: QueryConfigurationSummary;
}

export interface OpsBrainPluginSettings {
  apiBaseUrl: string;
  apiToken: string;
  evidenceTimeoutSeconds: number;
  answerTimeoutSeconds: number;
  vaultName: string;
}

export const DEFAULT_SETTINGS: OpsBrainPluginSettings = {
  apiBaseUrl: "http://127.0.0.1:8000",
  apiToken: "",
  evidenceTimeoutSeconds: 30,
  answerTimeoutSeconds: 600,
  vaultName: "",
};
