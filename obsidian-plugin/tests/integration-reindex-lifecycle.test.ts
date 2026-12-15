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
    apiToken: "operator-token",
    evidenceTimeoutSeconds: 30,
    answerTimeoutSeconds: 600,
    vaultName: "gold-vault",
    ...overrides,
  };
}

async function flushMicrotasks(turns = 30): Promise<void> {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve();
  }
}

function createTestView(app: FakeApp, settings: OpsBrainPluginSettings) {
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

test("F12/F13/F14/F15: reindex 202 -> queued -> running -> completed (skipped) refreshes doc status", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"] });

  const app = new FakeApp("gold-vault");
  app.setNote("services/order-api.md", {
    frontmatter: { document_id: "order-api", document_type: "service" },
    content: "---\ndocument_id: order-api\n---\n",
    activate: true,
  });

  let docFetchCount = 0;
  let pollCount = 0;
  const postedKeys: string[] = [];

  setMockRequestUrlHandler(async (req) => {
    if (req.url.endsWith("/api/v1/documents/order-api")) {
      docFetchCount += 1;
      return {
        status: 200,
        text: "",
        json: {
          request_id: `req-doc-${docFetchCount}`,
          document: {
            document_id: "order-api",
            document_type: "service",
            title: "Order API",
            document_status: "active",
            review_state: "approved",
            current_version: 2,
            retrieval_eligible: true,
            ineligibility_reasons: [],
            query_ready: docFetchCount >= 2,
            index_status: docFetchCount >= 2 ? "ready" : "stale",
            latest_ingestion_job_id: "ing-1",
          },
        },
      };
    }
    if (req.url.endsWith("/api/v1/reindex-jobs") && req.method === "POST") {
      postedKeys.push(req.headers?.["Idempotency-Key"] ?? "");
      return {
        status: 202,
        text: "",
        json: {
          request_id: "req-create-1",
          job_id: "job-101",
          status: "queued",
          scope_type: "documents",
          requested_document_count: 1,
          targets: ["chunks"],
          idempotency_replayed: false,
          status_url: "/api/v1/reindex-jobs/job-101",
        },
      };
    }
    if (req.url.endsWith("/api/v1/reindex-jobs/job-101") && req.method === "GET") {
      pollCount += 1;
      if (pollCount === 1) {
        return {
          status: 200,
          text: "",
          json: {
            request_id: "req-poll-1",
            job_id: "job-101",
            status: "running",
            scope_type: "documents",
            targets: ["chunks"],
            configuration: null,
            summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
            failures: [],
            submitted_at: "2026-12-15T00:00:00Z",
            started_at: "2026-12-15T00:00:01Z",
            completed_at: null,
          },
        };
      }
      return {
        status: 200,
        text: "",
        json: {
          request_id: "req-poll-2",
          job_id: "job-101",
          status: "completed",
          scope_type: "documents",
          targets: ["chunks"],
          configuration: null,
          summary: { requested: 1, rebuilt: 0, skipped: 1, failed: 0 },
          failures: [],
          submitted_at: "2026-12-15T00:00:00Z",
          started_at: "2026-12-15T00:00:01Z",
          completed_at: "2026-12-15T00:00:03Z",
        },
      };
    }
    throw new Error(`Unexpected request: ${req.method} ${req.url}`);
  });

  const view = createTestView(app, createSettings());
  await view.onOpen();
  await flushMicrotasks();

  const root = getContentEl(view);
  assert.match(root.getAllText(), /Stale/);
  assert.equal(docFetchCount, 1);

  // Open reindex confirm form & submit
  root.findButtonByText("Reindex")?.click();
  assert.match(root.getAllText(), /Reindex order-api/);
  root.findButtonByText("Submit")?.click();
  await flushMicrotasks();

  assert.equal(postedKeys.length, 1);
  assert.ok(postedKeys[0].length > 0);
  assert.match(root.getAllText(), /Reindex queued \(chunks\)/);
  assert.match(root.getAllText(), /Job: job-101/);

  // First poll -> running
  t.mock.timers.tick(3000);
  await flushMicrotasks();
  assert.match(root.getAllText(), /Reindex running \(chunks\)/);

  // Second poll -> completed (1 skipped) + triggers doc status refresh (F14, F15)
  t.mock.timers.tick(3000);
  await flushMicrotasks();
  assert.match(root.getAllText(), /Reindex completed \(chunks\)/);
  assert.match(root.getAllText(), /1 skipped \(of 1\)/);
  assert.doesNotMatch(root.getAllText(), /rebuilt/);
  assert.equal(docFetchCount, 2);
  assert.match(root.getAllText(), /Query ready/);

  await view.onClose();
});

test("E03/E11/E12/E13/E14: 403 permission error, safe retry same Idempotency-Key, note switch, token reset, and close cleanup", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"] });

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

  let postAttempt = 0;
  const seenKeys: string[] = [];

  setMockRequestUrlHandler(async (req) => {
    if (req.url.includes("/api/v1/documents/")) {
      const docId = req.url.endsWith("doc-a") ? "doc-a" : "doc-b";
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
    if (req.url.endsWith("/api/v1/reindex-jobs") && req.method === "POST") {
      postAttempt += 1;
      seenKeys.push(req.headers?.["Idempotency-Key"] ?? "");
      if (postAttempt === 1) {
        return {
          status: 403,
          text: "",
          json: {
            request_id: "req-403",
            error: { code: "forbidden", message: "Missing index:rebuild" },
          },
        };
      }
      if (postAttempt === 2) {
        return {
          status: 503,
          text: "",
          json: {
            request_id: "req-503",
            error: { code: "service_unavailable", message: "Busy" },
          },
        };
      }
      return {
        status: 202,
        text: "",
        json: {
          request_id: "req-202",
          job_id: "job-202",
          status: "queued",
          scope_type: "documents",
          requested_document_count: 1,
          targets: ["chunks"],
          idempotency_replayed: true,
          status_url: "/api/v1/reindex-jobs/job-202",
        },
      };
    }
    return {
      status: 200,
      text: "",
      json: {
        request_id: "req-poll-q",
        job_id: "job-202",
        status: "queued",
        scope_type: "documents",
        targets: ["chunks"],
        configuration: null,
        summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
        failures: [],
        submitted_at: "2026-12-15T00:00:00Z",
        started_at: null,
        completed_at: null,
      },
    };
  });

  const settings = createSettings({ apiToken: "reader-token" });
  const view = createTestView(app, settings);
  await view.onOpen();
  await flushMicrotasks();

  const root = getContentEl(view);

  // E03: Reader 403 -> permission denied, no Safe retry
  root.findButtonByText("Reindex")?.click();
  root.findButtonByText("Submit")?.click();
  await flushMicrotasks();
  assert.match(root.getAllText(), /lacks index:rebuild capability/);
  assert.equal(root.findButtonByText("Safe retry"), null);
  root.findButtonByText("Dismiss")?.click();

  // E11: Operator 503 -> Safe retry reuses exact same Idempotency-Key
  settings.apiToken = "operator-token";
  root.findButtonByText("Reindex")?.click();
  root.findButtonByText("Submit")?.click();
  await flushMicrotasks();
  assert.match(root.getAllText(), /temporarily unavailable \(503\)/);

  const retryBtn = root.findButtonByText("Safe retry");
  assert.ok(retryBtn);
  retryBtn.click();
  await flushMicrotasks();

  assert.equal(seenKeys.length, 3);
  assert.equal(seenKeys[1], seenKeys[2]);
  assert.match(root.getAllText(), /Reindex queued \(chunks\)/);

  // E12: switch to doc-b -> doc-a job not shown on doc-b
  app.setActiveNote("services/doc-b.md");
  await flushMicrotasks();
  assert.doesNotMatch(root.getAllText(), /job-202/);

  // E13: token change resets session state (doc-a saved job cleared)
  settings.apiToken = "other-token";
  view.resetSessionState();
  await flushMicrotasks();
  app.setActiveNote("services/doc-a.md");
  await flushMicrotasks();
  assert.doesNotMatch(root.getAllText(), /job-202/);

  // E14: close sidebar clears timers cleanly
  await view.onClose();
  t.mock.timers.tick(5000);
  await flushMicrotasks();
  assert.equal(root.children.length, 0);
});
