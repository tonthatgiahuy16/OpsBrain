import assert from "node:assert/strict";
import test from "node:test";

import { resolveActiveDocument } from "../src/active-note.ts";

test("returns ok with trimmed documentId and documentType", () => {
  const result = resolveActiveDocument(
    {
      path: "order-api/alerts/order-api-pool-saturation-alert.md",
      basename: "order-api-pool-saturation-alert",
    },
    {
      schema_version: 1,
      document_id: "  order-api-pool-saturation-alert  ",
      document_type: " alert ",
      document_status: "active",
    },
  );

  assert.deepEqual(result, {
    kind: "ok",
    documentId: "order-api-pool-saturation-alert",
    documentType: "alert",
    filePath: "order-api/alerts/order-api-pool-saturation-alert.md",
    title: "order-api-pool-saturation-alert",
  });
});

test("returns ok with null documentType when document_type is absent", () => {
  const result = resolveActiveDocument(
    { path: "notes/sample.md", basename: "sample" },
    { document_id: "sample-doc" },
  );

  assert.deepEqual(result, {
    kind: "ok",
    documentId: "sample-doc",
    documentType: null,
    filePath: "notes/sample.md",
    title: "sample",
  });
});

test("returns missing_document_id when frontmatter is missing or invalid", () => {
  const file = { path: "notes/no-id.md", basename: "no-id" };

  assert.deepEqual(resolveActiveDocument(file, undefined), {
    kind: "missing_document_id",
    filePath: "notes/no-id.md",
    title: "no-id",
  });

  assert.deepEqual(resolveActiveDocument(file, { document_id: "   " }), {
    kind: "missing_document_id",
    filePath: "notes/no-id.md",
    title: "no-id",
  });

  assert.deepEqual(resolveActiveDocument(file, { document_id: 123 }), {
    kind: "missing_document_id",
    filePath: "notes/no-id.md",
    title: "no-id",
  });
});

test("returns no_active_note when no Markdown note is open", () => {
  assert.deepEqual(resolveActiveDocument(null, { document_id: "ignored" }), {
    kind: "no_active_note",
  });
});
