import assert from "node:assert/strict";
import test from "node:test";

import { OpsBrainApiError } from "../src/api-client.ts";
import { ReindexController } from "../src/reindex-controller.ts";
import type {
  ReindexApiPort,
  ReindexControllerState,
} from "../src/reindex-controller.ts";
import type {
  ReindexJobCreateResponse,
  ReindexJobStateResponse,
} from "../src/types.ts";

function makeCreateResponse(
  overrides?: Partial<ReindexJobCreateResponse>,
): ReindexJobCreateResponse {
  return {
    request_id: "req_create",
    job_id: "job_1",
    status: "queued",
    scope_type: "documents",
    requested_document_count: 1,
    targets: ["chunks"],
    idempotency_replayed: false,
    status_url: "/api/v1/reindex-jobs/job_1",
    ...overrides,
  };
}

function makeStateResponse(
  overrides?: Partial<ReindexJobStateResponse>,
): ReindexJobStateResponse {
  return {
    request_id: "req_state",
    job_id: "job_1",
    status: "completed",
    scope_type: "documents",
    targets: ["chunks"],
    configuration: null,
    summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
    failures: [],
    submitted_at: null,
    started_at: null,
    completed_at: null,
    ...overrides,
  };
}

test("R04/R03: blocks submit when token is missing or reason is blank without calling API", async () => {
  let called = 0;
  const states: ReindexControllerState[] = [];
  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => {
        called += 1;
        return makeCreateResponse();
      },
      getReindexJob: async () => makeStateResponse(),
    }),
    hasToken: () => false,
    onStateChange: (s) => states.push(s),
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "refresh",
  });
  assert.equal(called, 0);
  assert.equal(controller.getState().kind, "failed");

  const withToken = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => {
        called += 1;
        return makeCreateResponse();
      },
      getReindexJob: async () => makeStateResponse(),
    }),
    hasToken: () => true,
    onStateChange: () => {},
  });
  await withToken.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "   ",
  });
  assert.equal(called, 0);
  assert.equal(withToken.getState().kind, "failed");
});

test("R07: safe retry after timeout reuses the exact same Idempotency-Key and payload", async () => {
  const seenKeys: string[] = [];
  let attempt = 0;
  let keyCounter = 0;

  const client: ReindexApiPort = {
    createReindexJob: async (_req, key) => {
      seenKeys.push(key);
      attempt += 1;
      if (attempt === 1) {
        throw new OpsBrainApiError("timeout", "Request timed out");
      }
      return makeCreateResponse({ idempotency_replayed: true, status: "completed" });
    },
    getReindexJob: async () => makeStateResponse(),
  };

  let terminalCount = 0;
  const controller = new ReindexController({
    getClient: () => client,
    hasToken: () => true,
    generateKey: () => `uuid-${++keyCounter}`,
    onStateChange: () => {},
    onJobTerminal: () => {
      terminalCount += 1;
    },
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "retry test",
  });
  assert.equal(controller.getState().kind, "failed");
  assert.deepEqual(seenKeys, ["uuid-1"]);

  await controller.retryLastSubmit();
  assert.deepEqual(seenKeys, ["uuid-1", "uuid-1"]);
  assert.equal(controller.getState().kind, "completed");
  assert.equal(terminalCount, 1);
  assert.equal(controller.hasActiveTimer(), false);
});

test("R09/R10: polls queued -> running -> completed and triggers terminal refresh", async () => {
  let pollCount = 0;
  let refreshedDoc: string | null = null;
  const client: ReindexApiPort = {
    createReindexJob: async () =>
      makeCreateResponse({ status: "queued", targets: ["embeddings"] }),
    getReindexJob: async () => {
      pollCount += 1;
      if (pollCount === 1) {
        return makeStateResponse({
          status: "running",
          targets: ["embeddings"],
          summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
        });
      }
      return makeStateResponse({
        status: "completed",
        targets: ["embeddings"],
        summary: { requested: 1, rebuilt: 0, skipped: 1, failed: 0 },
      });
    },
  };

  const controller = new ReindexController({
    getClient: () => client,
    hasToken: () => true,
    pollIntervalMs: 10,
    maxPollDurationMs: 5000,
    onStateChange: () => {},
    onJobTerminal: (docId) => {
      refreshedDoc = docId;
    },
  });

  await controller.submit({
    documentId: "doc-1",
    target: "embeddings",
    reason: "poll test",
  });
  assert.equal(controller.getState().kind, "tracking");

  await new Promise((resolve) => setTimeout(resolve, 60));
  const finalState = controller.getState();
  assert.equal(finalState.kind, "completed");
  assert.equal(refreshedDoc, "doc-1");
  assert.equal(controller.hasActiveTimer(), false);
});

test("R13/R14/R15: switching note, resetting session, or disposing stops polling and clears state", async () => {
  const client: ReindexApiPort = {
    createReindexJob: async () => makeCreateResponse({ status: "queued" }),
    getReindexJob: async () =>
      makeStateResponse({
        status: "running",
        summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
      }),
  };

  const controller = new ReindexController({
    getClient: () => client,
    hasToken: () => true,
    pollIntervalMs: 5000,
    onStateChange: () => {},
  });

  await controller.submit({
    documentId: "doc-A",
    target: "chunks",
    reason: "note A",
  });
  assert.equal(controller.getState().kind, "tracking");
  assert.equal(controller.hasActiveTimer(), true);

  controller.setActiveDocument("doc-B");
  assert.equal(controller.getState().kind, "idle");
  assert.equal(controller.hasActiveTimer(), false);

  await controller.submit({
    documentId: "doc-B",
    target: "chunks",
    reason: "note B",
  });
  assert.equal(controller.hasActiveTimer(), true);
  controller.resetSession();
  assert.equal(controller.getState().kind, "idle");
  assert.equal(controller.hasActiveTimer(), false);

  await controller.submit({
    documentId: "doc-B",
    target: "chunks",
    reason: "note B again",
  });
  assert.equal(controller.hasActiveTimer(), true);
  controller.dispose();
  assert.equal(controller.hasActiveTimer(), false);
});

test("pauses automatic polling after maxPollDurationMs and allows manual refresh", async () => {
  let currentNow = 0;
  let polls = 0;
  const client: ReindexApiPort = {
    createReindexJob: async () => makeCreateResponse({ status: "queued" }),
    getReindexJob: async () => {
      polls += 1;
      return makeStateResponse({
        status: polls >= 2 ? "completed" : "running",
        summary:
          polls >= 2
            ? { requested: 1, rebuilt: 1, skipped: 0, failed: 0 }
            : { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
      });
    },
  };

  const controller = new ReindexController({
    getClient: () => client,
    hasToken: () => true,
    pollIntervalMs: 10,
    maxPollDurationMs: 100,
    now: () => currentNow,
    onStateChange: () => {},
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "timeout test",
  });
  currentNow = 150;
  await new Promise((resolve) => setTimeout(resolve, 30));

  const pausedState = controller.getState();
  assert.equal(pausedState.kind, "tracking");
  assert.equal(pausedState.pollingPaused, true);
  assert.equal(pausedState.pauseReason, "polling_deadline");
  assert.equal(controller.hasActiveTimer(), false);

  await controller.refreshTrackingNow();
  assert.equal(controller.getState().kind, "completed");
});

test("R16 (P1): requested_document_count === 0 on POST transitions neutrally without tracking or polling", async () => {
  let getCalled = 0;
  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () =>
        makeCreateResponse({
          status: "running",
          requested_document_count: 0,
          idempotency_replayed: true,
        }),
      getReindexJob: async () => {
        getCalled += 1;
        return makeStateResponse();
      },
    }),
    hasToken: () => true,
    onStateChange: () => {},
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "revoked check",
  });
  const state = controller.getState();
  assert.equal(state.kind, "completed");
  if (state.kind === "completed") {
    assert.equal(state.job.summary.requested, 0);
  }
  assert.equal(getCalled, 0);
  assert.equal(controller.hasActiveTimer(), false);
});

test("P2: rejects mismatched target on POST or GET and separates GET retry from POST", async () => {
  const mismatchController = new ReindexController({
    getClient: () => ({
      createReindexJob: async () =>
        makeCreateResponse({ targets: ["chunks"] }),
      getReindexJob: async () => makeStateResponse({ targets: ["chunks"] }),
    }),
    hasToken: () => true,
    onStateChange: () => {},
  });
  await mismatchController.submit({
    documentId: "doc-1",
    target: "embeddings",
    reason: "target mismatch",
  });
  assert.equal(mismatchController.getState().kind, "failed");

  let postCount = 0;
  let getCount = 0;
  const getRetryController = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => {
        postCount += 1;
        return makeCreateResponse({ status: "completed", targets: ["chunks"] });
      },
      getReindexJob: async () => {
        getCount += 1;
        if (getCount <= 2) {
          throw new OpsBrainApiError("network", "temporary network drop");
        }
        return makeStateResponse({ status: "completed", targets: ["chunks"] });
      },
    }),
    hasToken: () => true,
    onStateChange: () => {},
  });

  await getRetryController.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "get error after terminal post",
  });
  assert.equal(postCount, 1);
  assert.equal(getCount, 1);
  const paused = getRetryController.getState();
  assert.equal(paused.kind, "tracking");
  if (paused.kind === "tracking") {
    assert.equal(paused.pollingPaused, true);
    assert.equal(paused.pauseReason, "status_fetch_failed");
  }

  await getRetryController.refreshTrackingNow();
  assert.equal(postCount, 1);
  assert.equal(getCount, 2);
  const stillPaused = getRetryController.getState();
  assert.equal(stillPaused.kind, "tracking");
  if (stillPaused.kind === "tracking") {
    assert.equal(stillPaused.pollingPaused, true);
    assert.equal(stillPaused.pauseReason, "status_fetch_failed");
  }
  assert.equal(getRetryController.hasActiveTimer(), false);

  await getRetryController.refreshTrackingNow();
  assert.equal(postCount, 1);
  assert.equal(getCount, 3);
  assert.equal(getRetryController.getState().kind, "completed");
});

test("P2 (per-document state): switching back to note A restores tracked job without new POST, resetSession clears all", async () => {
  let postCount = 0;
  let getCount = 0;
  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => {
        postCount += 1;
        return makeCreateResponse({ job_id: "job_A", status: "queued" });
      },
      getReindexJob: async () => {
        getCount += 1;
        return makeStateResponse({
          job_id: "job_A",
          status: getCount >= 1 ? "completed" : "running",
          summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
        });
      },
    }),
    hasToken: () => true,
    pollIntervalMs: 5000,
    onStateChange: () => {},
  });

  controller.setActiveDocument("doc-A");
  await controller.submit({
    documentId: "doc-A",
    target: "chunks",
    reason: "switch test",
  });
  assert.equal(postCount, 1);
  assert.equal(controller.getState().kind, "tracking");

  controller.setActiveDocument("doc-B");
  assert.equal(controller.getState().kind, "idle");
  assert.equal(controller.hasActiveTimer(), false);

  controller.setActiveDocument("doc-A");
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(postCount, 1);
  assert.equal(getCount, 1);
  assert.equal(controller.getState().kind, "completed");

  controller.resetSession();
  assert.equal(controller.getState().kind, "idle");
});

test("P2 (GET timeout): pauses auto-polling to avoid overlapping transport requests", async () => {
  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => makeCreateResponse({ status: "queued" }),
      getReindexJob: async () => {
        throw new OpsBrainApiError("timeout", "Request timed out");
      },
    }),
    hasToken: () => true,
    pollIntervalMs: 10,
    onStateChange: () => {},
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "get timeout",
  });
  await new Promise((resolve) => setTimeout(resolve, 30));
  const state = controller.getState();
  assert.equal(state.kind, "tracking");
  if (state.kind === "tracking") {
    assert.equal(state.pollingPaused, true);
    assert.equal(state.pauseReason, "request_timeout");
  }
  assert.equal(controller.hasActiveTimer(), false);
});

test("P3 (inconsistent POST completed -> GET running): continues tracking instead of failing", async () => {
  let getCount = 0;
  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => makeCreateResponse({ status: "completed" }),
      getReindexJob: async () => {
        getCount += 1;
        if (getCount === 1) {
          return makeStateResponse({
            status: "running",
            summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
          });
        }
        return makeStateResponse({
          status: "completed",
          summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
        });
      },
    }),
    hasToken: () => true,
    pollIntervalMs: 10,
    onStateChange: () => {},
  });

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "inconsistent post",
  });
  assert.equal(controller.getState().kind, "tracking");

  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(controller.getState().kind, "completed");
});

test("P2 (submitting switch + jobId GET dedup + ACL re-verify on return)", async () => {
  let resolvePost!: (v: ReindexJobCreateResponse) => void;
  let postCount = 0;
  let inFlightGets = 0;
  let maxConcurrentGets = 0;
  let resolveGet!: (v: ReindexJobStateResponse) => void;
  let getMode: "hold" | "completed" | "revoked_404" = "hold";

  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: () => {
        postCount += 1;
        return new Promise<ReindexJobCreateResponse>((res) => {
          resolvePost = res;
        });
      },
      getReindexJob: async () => {
        inFlightGets += 1;
        maxConcurrentGets = Math.max(maxConcurrentGets, inFlightGets);
        try {
          if (getMode === "hold") {
            return await new Promise<ReindexJobStateResponse>((res) => {
              resolveGet = res;
            });
          }
          if (getMode === "revoked_404") {
            throw new OpsBrainApiError("not_found", "Unavailable", { status: 404 });
          }
          return makeStateResponse({
            job_id: "job_sub",
            status: "completed",
            summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
          });
        } finally {
          inFlightGets -= 1;
        }
      },
    }),
    hasToken: () => true,
    pollIntervalMs: 5000,
    onStateChange: () => {},
  });

  controller.setActiveDocument("doc-A");
  const submitPromise = controller.submit({
    documentId: "doc-A",
    target: "chunks",
    reason: "switch during submit",
  });
  assert.equal(controller.getState().kind, "submitting");

  controller.setActiveDocument("doc-B");
  assert.equal(controller.getState().kind, "idle");

  resolvePost(makeCreateResponse({ job_id: "job_sub", status: "queued" }));
  await submitPromise;
  assert.equal(controller.getState().kind, "idle");

  // Return to A: restores tracking & starts 1 GET; rapid B->A before GET finishes must NOT start a 2nd GET.
  controller.setActiveDocument("doc-A");
  assert.equal(controller.getState().kind, "tracking");
  controller.setActiveDocument("doc-B");
  controller.setActiveDocument("doc-A");
  assert.equal(maxConcurrentGets, 1);

  resolveGet(
    makeStateResponse({
      job_id: "job_sub",
      status: "completed",
      summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
    }),
  );
  await new Promise((resolve) => setTimeout(resolve, 15));
  assert.equal(controller.getState().kind, "completed");
  assert.equal(postCount, 1);

  // Switch away and back after access revocation (404): cached completed result must re-verify via GET.
  getMode = "revoked_404";
  controller.setActiveDocument("doc-B");
  controller.setActiveDocument("doc-A");
  await new Promise((resolve) => setTimeout(resolve, 15));
  assert.equal(controller.getState().kind, "failed");
});

test("P2 (stopTracking): late GET from stopped job does not restore tracking or overwrite Job 2", async () => {
  let jobCounter = 0;
  let resolveGet1!: (v: ReindexJobStateResponse) => void;

  const controller = new ReindexController({
    getClient: () => ({
      createReindexJob: async () => {
        jobCounter += 1;
        return makeCreateResponse({
          job_id: jobCounter === 1 ? "job_1" : "job_2",
          status: "queued",
        });
      },
      getReindexJob: (jobId) => {
        if (jobId === "job_1") {
          return new Promise<ReindexJobStateResponse>((res) => {
            resolveGet1 = res;
          });
        }
        return Promise.resolve(
          makeStateResponse({ job_id: "job_2", status: "queued", summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 } }),
        );
      },
    }),
    hasToken: () => true,
    pollIntervalMs: 5000,
    onStateChange: () => {},
  });

  // Case 1: Stop tracking while GET for job_1 is in flight -> late GET must not restore tracking
  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "job 1",
  });
  const refreshPromise1 = controller.refreshTrackingNow();
  controller.stopTracking();
  assert.equal(controller.getState().kind, "idle");

  resolveGet1(
    makeStateResponse({
      job_id: "job_1",
      status: "running",
      summary: { requested: 1, rebuilt: 0, skipped: 0, failed: 0 },
    }),
  );
  await refreshPromise1;
  assert.equal(controller.getState().kind, "idle");
  assert.equal(controller.hasActiveTimer(), false);

  // Case 2: Stop job_1 while GET is in flight, then submit job_2 -> late GET for job_1 must not overwrite job_2
  jobCounter = 0;
  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "job 1 again",
  });
  const refreshPromise2 = controller.refreshTrackingNow();
  controller.stopTracking();

  await controller.submit({
    documentId: "doc-1",
    target: "chunks",
    reason: "job 2",
  });
  const stateBeforeLateGet = controller.getState();
  assert.equal(stateBeforeLateGet.kind, "tracking");
  if (stateBeforeLateGet.kind === "tracking") {
    assert.equal(stateBeforeLateGet.jobId, "job_2");
  }

  resolveGet1(
    makeStateResponse({
      job_id: "job_1",
      status: "completed",
      summary: { requested: 1, rebuilt: 1, skipped: 0, failed: 0 },
    }),
  );
  await refreshPromise2;

  const stateAfterLateGet = controller.getState();
  assert.equal(stateAfterLateGet.kind, "tracking");
  if (stateAfterLateGet.kind === "tracking") {
    assert.equal(stateAfterLateGet.jobId, "job_2");
  }
  controller.dispose();
});
