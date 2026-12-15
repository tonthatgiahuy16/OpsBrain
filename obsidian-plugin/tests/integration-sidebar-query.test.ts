import assert from "node:assert/strict";
import test from "node:test";

import {
  FakeApp,
  FakeElement,
  FakeLeaf,
  installObsidianMock,
  setMockRequestUrlHandler,
} from "./helpers/obsidian-mock.ts";
import type { OpsBrainPluginSettings } from "../src/types";

installObsidianMock();

const { OpsBrainApiClient } = await import("../src/api-client.ts");
const { OpsBrainView } = await import("../src/opsbrain-view.ts");

function createSettings(
  overrides: Partial<OpsBrainPluginSettings> = {},
): OpsBrainPluginSettings {
  return {
    apiBaseUrl: "http://127.0.0.1:8000",
    apiToken: "reader-token",
    evidenceTimeoutSeconds: 30,
    answerTimeoutSeconds: 600,
    vaultName: "gold-vault",
    ...overrides,
  };
}

async function flushAsync(ms = 10): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

function createTestView(
  app: FakeApp,
  settings: OpsBrainPluginSettings,
) {
  const leaf = new FakeLeaf();
  const view = new OpsBrainView(leaf as never, {
    getSettings: () => settings,
    createClient: () =>
      new OpsBrainApiClient({
        baseUrl: settings.apiBaseUrl,
        token: settings.apiToken,
        transport: async (req) => {
          const { requestUrl } = await import("obsidian");
          return requestUrl({
            url: req.url,
            method: req.method,
            headers: req.headers,
            body: req.body,
            throw: false,
          });
        },
      }),
  });
  (view as unknown as { app: FakeApp }).app = app;
  return view;
}

function getContentEl(view: InstanceType<typeof OpsBrainView>): FakeElement {
  return view.contentEl as unknown as FakeElement;
}

test("F01/F04/F05: sidebar shows active doc, Query ready, and Not eligible for deprecated doc", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("services/order-api.md", {
    frontmatter: { document_id: "order-api", document_type: "service" },
    content: "---\ndocument_id: order-api\n---\nOrder API doc\n",
    activate: true,
  });
  app.setNote("runbooks/legacy-cb.md", {
    frontmatter: { document_id: "legacy-cb", document_type: "runbook" },
    content: "---\ndocument_id: legacy-cb\n---\nDeprecated doc\n",
  });

  setMockRequestUrlHandler(async (req) => {
    if (req.url.endsWith("/api/v1/documents/order-api")) {
      return {
        status: 200,
        text: "",
        json: {
          request_id: "req-status-1",
          document: {
            document_id: "order-api",
            document_type: "service",
            title: "Order API",
            document_status: "active",
            review_state: "approved",
            current_version: 2,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: true,
            index_status: "ready",
            latest_ingestion_job_id: "job-ing-1",
          },
        },
      };
    }
    return {
      status: 200,
      text: "",
      json: {
        request_id: "req-status-2",
        document: {
          document_id: "legacy-cb",
          document_type: "runbook",
          title: "Legacy CB",
          document_status: "deprecated",
          review_state: "approved",
          current_version: 1,
          retrieval_eligible: false,
          ineligibility_reasons: ["document_status_not_active"],
          query_ready: false,
          index_status: "not_eligible",
          latest_ingestion_job_id: "job-ing-2",
        },
      },
    };
  });

  const view = createTestView(app, createSettings());
  await view.onOpen();
  await flushAsync();

  const root = getContentEl(view);
  assert.match(root.getAllText(), /order-api/);
  assert.match(root.getAllText(), /Query ready/);

  app.setActiveNote("runbooks/legacy-cb.md");
  await flushAsync();
  assert.match(root.getAllText(), /legacy-cb/);
  assert.match(root.getAllText(), /Not eligible/);

  root.findButtonByText("Details")?.click();
  assert.match(root.getAllText(), /document_status_not_active/);

  await view.onClose();
});

test("F02/F03: missing document_id warning and vault-wide query without active note", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("notes/scratch.md", {
    frontmatter: {},
    content: "# Scratch note without document_id\n",
    activate: true,
  });

  const requests: Array<{ url: string; body?: string }> = [];
  setMockRequestUrlHandler(async (req) => {
    requests.push({ url: req.url, body: req.body });
    return {
      status: 200,
      text: "",
      json: {
        request_id: "req-vault-1",
        query_id: "q-vault-1",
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
            document_id: "order-api",
            document_version: 2,
            chunk_id: "chunk-1",
            document_type: "service",
            title: "Order API",
            source_uri: "obsidian://gold-vault/services/order-api.md",
            excerpt: "Order API handles checkout requests.",
          },
        ],
      },
    };
  });

  const view = createTestView(app, createSettings());
  await view.onOpen();
  await flushAsync();

  const root = getContentEl(view);
  assert.match(root.getAllText(), /Missing document_id/);
  assert.equal(requests.length, 0);

  app.setActiveNote(null);
  await flushAsync();
  assert.match(root.getAllText(), /No active Markdown note/);
  assert.match(root.getAllText(), /Vault-wide/);

  view.setMode("evidence_only");
  const textarea = root.querySelector("textarea");
  assert.ok(textarea);
  textarea.value = "How does order api work?";
  textarea.dispatchEvent("input");

  root.findButtonByText("Search")?.click();
  await flushAsync();

  assert.equal(requests.length, 1);
  const parsedBody = JSON.parse(requests[0].body ?? "{}");
  assert.equal(parsedBody.context, undefined);
  assert.equal(parsedBody.response_mode, "evidence_only");
  assert.match(root.getAllText(), /Retrieved evidence/);

  await view.onClose();
});

test("F06/F07/F08/F09/F10: answer with citations, chip scroll, open source at excerpt line, and context preserved on note switch", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("services/order-api.md", {
    frontmatter: { document_id: "order-api", document_type: "service" },
    content: [
      "---",
      "document_id: order-api",
      "---",
      "# Order API",
      "Line 4",
      "Timeout is 30 seconds for upstream calls.",
    ].join("\n"),
    activate: true,
  });
  app.setNote("services/billing-api.md", {
    frontmatter: { document_id: "billing-api", document_type: "service" },
    content: "---\ndocument_id: billing-api\n---\nBilling\n",
  });

  setMockRequestUrlHandler(async (req) => {
    if (req.url.includes("/api/v1/documents/")) {
      const docId = req.url.endsWith("order-api") ? "order-api" : "billing-api";
      return {
        status: 200,
        text: "",
        json: {
          request_id: `req-${docId}`,
          document: {
            document_id: docId,
            document_type: "service",
            title: docId,
            document_status: "active",
            review_state: "approved",
            current_version: 1,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: true,
            index_status: "ready",
            latest_ingestion_job_id: null,
          },
        },
      };
    }
    return {
      status: 200,
      text: "",
      json: {
        request_id: "req-ans-1",
        query_id: "q-ans-1",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: "Upstream timeout is 30 seconds [cit_1].",
        citations: ["cit_1"],
        abstained: false,
        abstention_reason: null,
        evidence: [
          {
            citation_id: "cit_1",
            document_id: "order-api",
            document_version: 1,
            chunk_id: "chunk-1",
            document_type: "service",
            title: "Order API",
            source_uri: "obsidian://gold-vault/services/order-api.md",
            excerpt: "Timeout is 30 seconds for upstream calls.",
          },
        ],
        configuration: { generator_model: "qwen2.5:7b" },
      },
    };
  });

  const view = createTestView(app, createSettings());
  await view.onOpen();
  await flushAsync();

  const root = getContentEl(view);
  const textarea = root.querySelector("textarea");
  assert.ok(textarea);
  textarea.value = "What is the upstream timeout?";
  textarea.dispatchEvent("input");
  root.findButtonByText("Ask")?.click();
  await flushAsync();

  assert.match(root.getAllText(), /Upstream timeout is 30 seconds/);
  const chip = root.querySelector(".opsbrain-citation-chip");
  const card = root.querySelector('.opsbrain-card[data-citation-id="cit_1"]');
  assert.ok(chip);
  assert.ok(card);
  chip.click();
  assert.equal(card.scrollIntoViewCalls.length, 1);
  assert.equal(card.hasClass("opsbrain-card-highlight"), true);

  const openSourceBtn = root.querySelector(".opsbrain-open-source-btn");
  assert.ok(openSourceBtn);
  openSourceBtn.click();
  await flushAsync();

  const opened = app.getOpenedFiles();
  assert.equal(opened.length, 1);
  assert.equal(opened[0].path, "services/order-api.md");
  assert.equal(opened[0].line, 5);

  // F10: switching note after query preserves results and shows context banner
  app.setActiveNote("services/billing-api.md");
  await flushAsync();
  assert.match(root.getAllText(), /Showing results for context: order-api/);
  assert.match(root.getAllText(), /Upstream timeout is 30 seconds/);

  await view.onClose();
});

test("F11/E09: abstained response renders safely and invalid citation blocks answer", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("services/order-api.md", {
    frontmatter: { document_id: "order-api", document_type: "service" },
    content: "---\ndocument_id: order-api\n---\n",
    activate: true,
  });

  let queryCount = 0;
  setMockRequestUrlHandler(async (req) => {
    if (req.url.includes("/api/v1/documents/")) {
      return {
        status: 200,
        text: "",
        json: {
          request_id: "req-doc",
          document: {
            document_id: "order-api",
            document_type: "service",
            title: "Order API",
            document_status: "active",
            review_state: "approved",
            current_version: 1,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: true,
            index_status: "ready",
            latest_ingestion_job_id: null,
          },
        },
      };
    }
    queryCount += 1;
    if (queryCount === 1) {
      return {
        status: 200,
        text: "",
        json: {
          request_id: "req-abs-1",
          query_id: "q-abs-1",
          status: "abstained",
          strategy_used: "hybrid",
          response_mode: "answer",
          answer: null,
          citations: [],
          abstained: true,
          abstention_reason: "no_eligible_evidence",
          evidence: [],
        },
      };
    }
    return {
      status: 200,
      text: "",
      json: {
        request_id: "req-bad-cit",
        query_id: "q-bad-cit",
        status: "answered",
        strategy_used: "hybrid",
        response_mode: "answer",
        answer: "Secret leaked [cit_99].",
        citations: ["cit_99"],
        abstained: false,
        abstention_reason: null,
        evidence: [
          {
            citation_id: "cit_1",
            document_id: "order-api",
            document_version: 1,
            chunk_id: "c1",
            document_type: "service",
            title: "Order API",
            source_uri: "obsidian://gold-vault/services/order-api.md",
            excerpt: "Excerpt",
          },
        ],
      },
    };
  });

  const view = createTestView(app, createSettings());
  await view.onOpen();
  await flushAsync();

  const root = getContentEl(view);
  const textarea = root.querySelector("textarea")!;
  textarea.value = "Unknown fact?";
  textarea.dispatchEvent("input");
  root.findButtonByText("Ask")?.click();
  await flushAsync();

  assert.match(root.getAllText(), /Insufficient evidence to answer safely/);
  assert.match(root.getAllText(), /No eligible evidence matched your query/);

  // E09: invalid citation blocks answer
  root.findButtonByText("Ask again")?.click();
  const textarea2 = root.querySelector("textarea")!;
  textarea2.value = "Trigger bad citation";
  textarea2.dispatchEvent("input");
  root.findButtonByText("Ask")?.click();
  await flushAsync();

  assert.match(root.getAllText(), /Blocked invalid answer/);
  assert.doesNotMatch(root.getAllText(), /Secret leaked/);

  await view.onClose();
});

test("E01/E04/E05/E07: missing token, 404 doc status, network error, and query timeout do not hang sidebar", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("services/missing.md", {
    frontmatter: { document_id: "missing-doc", document_type: "service" },
    content: "---\ndocument_id: missing-doc\n---\n",
    activate: true,
  });

  let transportCalls = 0;
  setMockRequestUrlHandler(async () => {
    transportCalls += 1;
    return { status: 404, text: "", json: { error: { code: "document_not_found" } } };
  });

  // E01: missing token sends zero requests
  const settings = createSettings({ apiToken: "   " });
  const view = createTestView(app, settings);
  await view.onOpen();
  await flushAsync();
  assert.equal(transportCalls, 0);
  assert.match(getContentEl(view).getAllText(), /Configure Bearer token/);

  // E04 + E05 + E07: with token -> 404 status, network error, and timeout
  settings.apiToken = "valid-token";
  settings.evidenceTimeoutSeconds = 1;

  let queryAttempt = 0;
  setMockRequestUrlHandler(async (req) => {
    if (req.url.includes("/api/v1/documents/")) {
      return {
        status: 404,
        text: "",
        json: { request_id: "req-404", error: { code: "document_not_found" } },
      };
    }
    queryAttempt += 1;
    if (queryAttempt === 1) {
      throw new Error("ECONNREFUSED");
    }
    // Hang longer than timeoutMs (1000ms minimum)
    await new Promise((resolve) => setTimeout(resolve, 1200));
    return { status: 500, text: "", json: {} };
  });

  view.resetSessionState();
  await flushAsync();
  const root = getContentEl(view);
  assert.match(root.getAllText(), /Status unavailable \(404\)/);

  view.setMode("evidence_only");
  const textarea = root.querySelector("textarea")!;
  textarea.value = "Ping backend";
  textarea.dispatchEvent("input");
  root.findButtonByText("Search")?.click();
  await flushAsync();

  assert.match(root.getAllText(), /Unable to reach OpsBrain API: ECONNREFUSED/);
  assert.ok(root.findButtonByText("Retry"));

  // Retry triggers timeout (E07)
  root.findButtonByText("Retry")?.click();
  await flushAsync(1050);
  assert.match(root.getAllText(), /Request timed out/);
  assert.equal(root.findButtonByText("Search")?.disabled, false);

  await view.onClose();
});

test("E12/E13/E14 & session cache: note switch, token change, and sidebar close drop stale responses and clear state", async () => {
  const app = new FakeApp("gold-vault");
  app.setNote("services/doc-a.md", {
    frontmatter: { document_id: "doc-a", document_type: "service" },
    content: "---\ndocument_id: doc-a\n---\n",
    activate: true,
  });
  app.setNote("services/doc-b.md", {
    frontmatter: { document_id: "doc-b", document_type: "service" },
    content: "---\ndocument_id: doc-b\n---\n",
  });

  let resolveDocA!: (val: { status: number; text: string; json: unknown }) => void;
  let resolveQuery!: (val: { status: number; text: string; json: unknown }) => void;

  setMockRequestUrlHandler(async (req) => {
    if (req.url.endsWith("/api/v1/documents/doc-a")) {
      return new Promise((resolve) => {
        resolveDocA = resolve;
      });
    }
    if (req.url.endsWith("/api/v1/documents/doc-b")) {
      return {
        status: 200,
        text: "",
        json: {
          request_id: "req-b",
          document: {
            document_id: "doc-b",
            document_type: "service",
            title: "Doc B",
            document_status: "active",
            review_state: "approved",
            current_version: 2,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: true,
            index_status: "ready",
            latest_ingestion_job_id: null,
          },
        },
      };
    }
    return new Promise((resolve) => {
      resolveQuery = resolve;
    });
  });

  const settings = createSettings({ apiToken: "token-user-1" });
  const view = createTestView(app, settings);
  await view.onOpen();
  await flushAsync();

  // E12: switch to doc-b before doc-a status resolves
  app.setActiveNote("services/doc-b.md");
  await flushAsync();
  resolveDocA({
    status: 200,
    text: "",
    json: {
      request_id: "req-a",
      document: {
        document_id: "doc-a",
        document_type: "service",
        title: "Doc A",
        document_status: "deprecated",
        review_state: "approved",
        current_version: 1,
        retrieval_eligible: false,
        ineligibility_reasons: ["document_status_not_active"],
        query_ready: false,
        index_status: "not_eligible",
        latest_ingestion_job_id: null,
      },
    },
  });
  await flushAsync();
  const root = getContentEl(view);
  assert.match(root.getAllText(), /doc-b/);
  assert.match(root.getAllText(), /Query ready/);
  assert.doesNotMatch(root.getAllText(), /Not eligible/);

  // E13 & session cache: start query as user-1, change token mid-query -> stale response ignored, question cleared
  const textarea = root.querySelector("textarea")!;
  textarea.value = "Sensitive user 1 question";
  textarea.dispatchEvent("input");
  root.findButtonByText("Ask")?.click();
  await flushAsync();

  settings.apiToken = "token-user-2";
  view.resetSessionState();
  await flushAsync();

  resolveQuery({
    status: 200,
    text: "",
    json: {
      request_id: "req-stale-q",
      query_id: "q-stale",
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
          document_id: "doc-b",
          document_version: 2,
          chunk_id: "c1",
          document_type: "service",
          title: "Restricted User 1 Result",
          source_uri: "obsidian://gold-vault/services/doc-b.md",
          excerpt: "Restricted secret",
        },
      ],
    },
  });
  await flushAsync();

  assert.doesNotMatch(root.getAllText(), /Restricted User 1 Result/);
  assert.equal(root.querySelector("textarea")?.value, "");

  // E14: close sidebar drops late responses and clears timers
  await view.onClose();
  assert.equal(root.children.length, 0);
});
