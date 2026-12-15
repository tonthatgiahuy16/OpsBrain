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

export type DocumentIndexStatus =
  | "not_eligible"
  | "pending"
  | "ready"
  | "stale"
  | "failed";

export interface DocumentState {
  document_id: string;
  document_type: string;
  title: string;
  document_status: string;
  review_state: string;
  current_version: number;
  retrieval_eligible: boolean;
  ineligibility_reasons: string[];
  query_ready: boolean;
  index_status: DocumentIndexStatus;
  latest_ingestion_job_id: string | null;
}

export interface DocumentStateResponse {
  request_id: string;
  document: DocumentState;
}

export type ReindexTarget =
  | "chunks"
  | "embeddings"
  | "full_text"
  | "relationships";

export type ReindexJobStatus =
  | "queued"
  | "running"
  | "completed"
  | "completed_with_errors"
  | "failed";

export interface ReindexRequest {
  scope: {
    type: "documents";
    document_ids: [string];
  };
  targets: [ReindexTarget];
  reason: string;
  configuration_id?: string;
}

export interface ReindexJobCreateResponse {
  request_id: string;
  job_id: string;
  status: ReindexJobStatus;
  scope_type: string;
  requested_document_count: number;
  targets: ReindexTarget[];
  idempotency_replayed: boolean;
  status_url: string;
}

export interface ReindexJobSummary {
  requested: number;
  rebuilt: number;
  skipped: number;
  failed: number;
}

export interface ReindexJobFailure {
  document_id: string | null;
  code: string;
  message: string;
}

export interface ReindexJobConfiguration {
  chunking_version: string;
  embedding_model: string | null;
  embedding_model_revision: string | null;
  embedding_dimensions: number | null;
}

export interface ReindexJobStateResponse {
  request_id: string;
  job_id: string;
  status: ReindexJobStatus;
  scope_type: string;
  targets: ReindexTarget[];
  configuration: ReindexJobConfiguration | null;
  summary: ReindexJobSummary;
  failures: ReindexJobFailure[];
  submitted_at: string | null;
  started_at: string | null;
  completed_at: string | null;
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
