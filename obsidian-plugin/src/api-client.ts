import { parseDocumentStateResponse } from "./document-state.ts";
import { ContractValidationError, parseQueryResponse } from "./query-response.ts";
import {
  parseReindexJobCreateResponse,
  parseReindexJobStateResponse,
} from "./reindex-job.ts";
import type {
  DocumentStateResponse,
  QueryRequest,
  QueryResponse,
  ReindexJobCreateResponse,
  ReindexJobStateResponse,
  ReindexRequest,
  ReindexTarget,
} from "./types";

export interface HttpRequest {
  url: string;
  method: "POST" | "GET";
  headers: Record<string, string>;
  body?: string;
}

export interface HttpResponse {
  status: number;
  text: string;
  json?: unknown;
}

export type HttpTransport = (request: HttpRequest) => Promise<HttpResponse>;

export type ApiErrorKind =
  | "authentication"
  | "permission"
  | "not_found"
  | "conflict"
  | "validation"
  | "unavailable"
  | "timeout"
  | "network"
  | "contract"
  | "http";

export class OpsBrainApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status?: number;
  readonly code?: string;
  readonly requestId?: string;

  constructor(
    kind: ApiErrorKind,
    message: string,
    options?: { status?: number; code?: string; requestId?: string },
  ) {
    super(message);
    this.name = "OpsBrainApiError";
    this.kind = kind;
    this.status = options?.status;
    this.code = options?.code;
    this.requestId = options?.requestId;
  }
}

export interface ApiClientConfig {
  baseUrl: string;
  token: string;
  transport: HttpTransport;
}

function normalizeBaseUrl(rawUrl: string): string {
  const trimmed = rawUrl.trim().replace(/\/+$/, "");
  if (trimmed.length === 0) {
    throw new OpsBrainApiError("validation", "API base URL is not configured.");
  }
  return trimmed;
}

/**
 * Return true when two API base URLs differ in origin (scheme, host, or port).
 */
export function hasApiOriginChanged(previousUrl: string, nextUrl: string): boolean {
  const prev = previousUrl.trim().replace(/\/+$/, "");
  const next = nextUrl.trim().replace(/\/+$/, "");
  if (prev === next) {
    return false;
  }
  try {
    return new URL(prev).origin !== new URL(next).origin;
  } catch {
    return true;
  }
}

function extractErrorMeta(parsed: unknown): {
  code?: string;
  detail?: string;
  requestId?: string;
} {
  if (typeof parsed !== "object" || parsed === null) {
    return {};
  }
  const obj = parsed as Record<string, unknown>;
  const errorObj =
    typeof obj.error === "object" && obj.error !== null
      ? (obj.error as Record<string, unknown>)
      : null;

  const code =
    typeof errorObj?.code === "string"
      ? errorObj.code
      : typeof obj.detail === "string"
        ? obj.detail
        : undefined;
  const detail =
    typeof errorObj?.message === "string"
      ? errorObj.message
      : typeof obj.detail === "string"
        ? obj.detail
        : undefined;
  const requestId =
    typeof obj.request_id === "string" ? obj.request_id : undefined;

  return { code, detail, requestId };
}

function mapHttpError(status: number, parsedBody: unknown): OpsBrainApiError {
  const meta = extractErrorMeta(parsedBody);
  const suffix = meta.code ? ` (${meta.code})` : "";

  switch (status) {
    case 401:
      return new OpsBrainApiError(
        "authentication",
        `Authentication failed${suffix}. Check your OpsBrain Bearer token.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    case 403:
      return new OpsBrainApiError(
        "permission",
        `Permission denied${suffix}. Your principal lacks the required capability.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    case 404:
      return new OpsBrainApiError(
        "not_found",
        `Requested resource or context is unavailable${suffix}.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    case 409:
      return new OpsBrainApiError(
        "conflict",
        `Request conflict${suffix}.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    case 422:
      return new OpsBrainApiError(
        "validation",
        `Invalid request input${suffix}.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    case 502:
    case 503:
      return new OpsBrainApiError(
        "unavailable",
        `OpsBrain backend service is temporarily unavailable${suffix}.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
    default:
      return new OpsBrainApiError(
        "http",
        `Unexpected HTTP ${status}${suffix}.`,
        { status, code: meta.code, requestId: meta.requestId },
      );
  }
}

function parseJsonSafe(response: HttpResponse): unknown {
  if (response.json !== undefined) {
    return response.json;
  }
  if (response.text.trim().length === 0) {
    return null;
  }
  return JSON.parse(response.text) as unknown;
}

export class OpsBrainApiClient {
  private readonly config: ApiClientConfig;

  constructor(config: ApiClientConfig) {
    this.config = config;
  }

  async query(
    request: QueryRequest,
    options?: { timeoutMs?: number },
  ): Promise<QueryResponse> {
    const parsedBody = await this.sendJson(
      {
        path: "/api/v1/queries",
        method: "POST",
        body: JSON.stringify(request),
      },
      options?.timeoutMs ?? 30_000,
    );

    try {
      const parsed = parseQueryResponse(parsedBody);
      if (parsed.response_mode !== request.response_mode) {
        throw new ContractValidationError(
          `Response mode "${parsed.response_mode}" does not match requested "${request.response_mode}"`,
        );
      }
      return parsed;
    } catch (err) {
      if (err instanceof ContractValidationError) {
        throw new OpsBrainApiError("contract", err.message);
      }
      throw err;
    }
  }

  async getDocumentState(
    documentId: string,
    options?: { timeoutMs?: number },
  ): Promise<DocumentStateResponse> {
    const trimmedId = documentId.trim();
    if (trimmedId.length === 0) {
      throw new OpsBrainApiError("validation", "Document ID must not be empty.");
    }

    const parsedBody = await this.sendJson(
      {
        path: `/api/v1/documents/${encodeURIComponent(trimmedId)}`,
        method: "GET",
      },
      options?.timeoutMs ?? 15_000,
    );

    try {
      const parsed = parseDocumentStateResponse(parsedBody);
      if (parsed.document.document_id !== trimmedId) {
        throw new ContractValidationError(
          `Document ID "${parsed.document.document_id}" does not match requested "${trimmedId}"`,
        );
      }
      return parsed;
    } catch (err) {
      if (err instanceof ContractValidationError) {
        throw new OpsBrainApiError("contract", err.message);
      }
      throw err;
    }
  }

  async createReindexJob(
    request: ReindexRequest,
    idempotencyKey: string,
    options?: { timeoutMs?: number },
  ): Promise<ReindexJobCreateResponse> {
    const trimmedKey = idempotencyKey.trim();
    if (trimmedKey.length === 0) {
      throw new OpsBrainApiError(
        "validation",
        "Idempotency-Key must not be empty.",
      );
    }

    const parsedBody = await this.sendJson(
      {
        path: "/api/v1/reindex-jobs",
        method: "POST",
        body: JSON.stringify(request),
        headers: {
          "Idempotency-Key": trimmedKey,
        },
      },
      options?.timeoutMs ?? 15_000,
    );

    try {
      const parsed = parseReindexJobCreateResponse(parsedBody);
      if (parsed.scope_type !== request.scope.type) {
        throw new ContractValidationError(
          `Scope type "${parsed.scope_type}" does not match requested "${request.scope.type}"`,
        );
      }
      if (
        parsed.targets.length !== request.targets.length ||
        parsed.targets[0] !== request.targets[0]
      ) {
        throw new ContractValidationError(
          `Targets "${parsed.targets.join(",")}" do not match requested "${request.targets.join(",")}"`,
        );
      }
      return parsed;
    } catch (err) {
      if (err instanceof ContractValidationError) {
        throw new OpsBrainApiError("contract", err.message);
      }
      throw err;
    }
  }

  async getReindexJob(
    jobId: string,
    options?: {
      timeoutMs?: number;
      expectedScopeType?: string;
      expectedTarget?: ReindexTarget;
    },
  ): Promise<ReindexJobStateResponse> {
    const trimmedId = jobId.trim();
    if (trimmedId.length === 0) {
      throw new OpsBrainApiError("validation", "Job ID must not be empty.");
    }

    const parsedBody = await this.sendJson(
      {
        path: `/api/v1/reindex-jobs/${encodeURIComponent(trimmedId)}`,
        method: "GET",
      },
      options?.timeoutMs ?? 15_000,
    );

    try {
      const parsed = parseReindexJobStateResponse(parsedBody);
      if (parsed.job_id !== trimmedId) {
        throw new ContractValidationError(
          `Job ID "${parsed.job_id}" does not match requested "${trimmedId}"`,
        );
      }
      if (
        options?.expectedScopeType !== undefined &&
        parsed.scope_type !== options.expectedScopeType
      ) {
        throw new ContractValidationError(
          `Scope type "${parsed.scope_type}" does not match expected "${options.expectedScopeType}"`,
        );
      }
      if (
        options?.expectedTarget !== undefined &&
        (parsed.targets.length !== 1 || parsed.targets[0] !== options.expectedTarget)
      ) {
        throw new ContractValidationError(
          `Targets "${parsed.targets.join(",")}" do not match expected "${options.expectedTarget}"`,
        );
      }
      return parsed;
    } catch (err) {
      if (err instanceof ContractValidationError) {
        throw new OpsBrainApiError("contract", err.message);
      }
      throw err;
    }
  }

  private async sendJson(
    req: {
      path: string;
      method: "POST" | "GET";
      body?: string;
      headers?: Record<string, string>;
    },
    timeoutMs: number,
  ): Promise<unknown> {
    const baseUrl = normalizeBaseUrl(this.config.baseUrl);
    const token = this.config.token.trim();
    if (token.length === 0) {
      throw new OpsBrainApiError(
        "authentication",
        "API Bearer token is missing. Configure it in OpsBrain plugin settings.",
      );
    }

    const headers: Record<string, string> = {
      Authorization: `Bearer ${token}`,
      ...req.headers,
    };
    if (req.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    const httpRequest: HttpRequest = {
      url: `${baseUrl}${req.path}`,
      method: req.method,
      headers,
      body: req.body,
    };

    let timerId: ReturnType<typeof setTimeout> | undefined;
    const responsePromise = this.config.transport(httpRequest).catch((err) => {
      if (err instanceof OpsBrainApiError) {
        throw err;
      }
      const message = err instanceof Error ? err.message : String(err);
      throw new OpsBrainApiError(
        "network",
        `Unable to reach OpsBrain API: ${message}`,
      );
    });

    const timeoutPromise = new Promise<never>((_, reject) => {
      timerId = setTimeout(() => {
        reject(
          new OpsBrainApiError(
            "timeout",
            `Request timed out after ${Math.round(timeoutMs / 1000)}s.`,
          ),
        );
      }, timeoutMs);
    });

    let response: HttpResponse;
    try {
      response = await Promise.race([responsePromise, timeoutPromise]);
    } finally {
      if (timerId !== undefined) {
        clearTimeout(timerId);
      }
    }

    let parsedBody: unknown;
    try {
      parsedBody = parseJsonSafe(response);
    } catch {
      throw new OpsBrainApiError(
        "contract",
        `OpsBrain API returned invalid JSON (HTTP ${response.status}).`,
        { status: response.status },
      );
    }

    if (response.status < 200 || response.status >= 300) {
      throw mapHttpError(response.status, parsedBody);
    }

    return parsedBody;
  }
}
