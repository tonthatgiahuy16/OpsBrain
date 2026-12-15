import assert from "node:assert/strict";
import test from "node:test";

import {
  findExcerptLineNumber,
  parseSourceUri,
  resolveSourceNoteTarget,
  verifySourceDocumentId,
} from "../src/source-note.ts";

test("A10: resolves valid obsidian:// source_uri in matching vault", () => {
  const result = resolveSourceNoteTarget(
    "obsidian://gold-vault/order-api/alerts/order-api-pool-saturation-alert.md",
    "gold-vault",
  );

  assert.deepEqual(result, {
    ok: true,
    vault: "gold-vault",
    relativePath: "order-api/alerts/order-api-pool-saturation-alert.md",
  });
});

test("A11: rejects path traversal and non-obsidian schemes", () => {
  const traversal = parseSourceUri(
    "obsidian://gold-vault/order-api/../../etc/passwd.md",
  );
  assert.equal(traversal.ok, false);
  if (!traversal.ok) {
    assert.equal(traversal.kind, "path_traversal");
  }

  const encodedTraversal = parseSourceUri(
    "obsidian://gold-vault/order-api/%2e%2e/secret.md",
  );
  assert.equal(encodedTraversal.ok, false);

  const fileUri = parseSourceUri("file:///C:/secret.md");
  assert.equal(fileUri.ok, false);

  const httpUri = parseSourceUri("https://example.com/note.md");
  assert.equal(httpUri.ok, false);
});

test("A12: rejects source_uri belonging to a different vault", () => {
  const result = resolveSourceNoteTarget(
    "obsidian://other-vault/order-api/alert.md",
    "gold-vault",
  );
  assert.equal(result.ok, false);
  if (!result.ok) {
    assert.equal(result.kind, "wrong_vault");
  }
});

test("A13: verifies frontmatter document_id matches expected citation document_id", () => {
  assert.deepEqual(
    verifySourceDocumentId("order-api-pool-saturation-alert", {
      document_id: "order-api-pool-saturation-alert",
    }),
    { ok: true },
  );

  const mismatch = verifySourceDocumentId("expected-doc", {
    document_id: "other-doc",
  });
  assert.equal(mismatch.ok, false);

  const missing = verifySourceDocumentId("expected-doc", undefined);
  assert.equal(missing.ok, false);
});

test("findExcerptLineNumber locates exact, CRLF, and truncated excerpts", () => {
  const noteContent = [
    "---",
    "document_id: order-api-alert",
    "---",
    "",
    "# Summary",
    "Early-warning alert fired when pool utilization exceeds 85% for 5 minutes.",
    "",
    "## Action",
    "Inspect db_pool_checkout_wait_seconds p95.",
  ].join("\r\n");

  assert.equal(
    findExcerptLineNumber(
      noteContent,
      "Early-warning alert fired when pool utilization exceeds 85% for 5 minutes.",
    ),
    5,
  );

  assert.equal(
    findExcerptLineNumber(
      noteContent,
      "Inspect db_pool_checkout_wait_seconds p95.\nExtra trailing line not in file",
    ),
    8,
  );

  assert.equal(findExcerptLineNumber(noteContent, "Non-existent text"), null);
});
