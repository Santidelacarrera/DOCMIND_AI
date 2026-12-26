// Unit tests for the multi-document chat helpers (M6). Run with `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  MAX_SCOPE_DOCUMENTS,
  buildRequest,
  citationHref,
  citationLabel,
  askErrorMessage,
  contradictionKindLabel,
  errorMessage,
  queryTarget,
  resultHeading,
  usesClassicAsk,
  toggleDocument,
  validateRequest,
  type ScopeState,
} from "../../lib/multidoc.ts";

const scope = (over: Partial<ScopeState> = {}): ScopeState => ({
  kind: "organization",
  projectId: "",
  documentIds: [],
  tag: "",
  category: "",
  ...over,
});

describe("validateRequest", () => {
  it("accepts an organization-wide question only in answer mode", () => {
    assert.equal(validateRequest("¿Cuál es la multa?", "answer", scope()), null);
    assert.match(validateRequest("¿Cuál es la multa?", "obligations", scope()) ?? "", /alcance/);
  });

  it("needs two documents to compare or find contradictions", () => {
    const one = scope({ kind: "documents", documentIds: ["a"] });
    assert.match(validateRequest("multa", "compare", one) ?? "", /al menos dos/);
    assert.match(validateRequest("multa", "contradictions", one) ?? "", /al menos dos/);
    assert.equal(validateRequest("multa", "obligations", one), null);
    assert.equal(validateRequest("multa", "compare", scope({ kind: "documents", documentIds: ["a", "a", "b"] })), null);
  });

  it("checks the question length and each scope's own field", () => {
    assert.match(validateRequest("ab", "answer", scope()) ?? "", /3 caracteres/);
    assert.match(validateRequest("x".repeat(501), "answer", scope()) ?? "", /500/);
    assert.match(validateRequest("multa", "answer", scope({ kind: "project" })) ?? "", /proyecto/);
    assert.match(validateRequest("multa", "answer", scope({ kind: "tag", tag: "  " })) ?? "", /etiqueta/);
    assert.match(validateRequest("multa", "answer", scope({ kind: "category" })) ?? "", /categoría/);
    assert.match(validateRequest("multa", "answer", scope({ kind: "documents" })) ?? "", /al menos un documento/);
  });

  it("refuses more than the document limit", () => {
    const many = Array.from({ length: MAX_SCOPE_DOCUMENTS + 1 }, (_, i) => `d${i}`);
    assert.match(validateRequest("multa", "obligations", scope({ kind: "documents", documentIds: many })) ?? "", /25/);
  });
});

describe("buildRequest", () => {
  it("sends only the chosen scope", () => {
    assert.deepEqual(buildRequest(" ¿multa? ", "answer", scope()), { question: "¿multa?", mode: "answer", top_k: 4 });
    assert.deepEqual(buildRequest("q?", "compare", scope({ kind: "documents", documentIds: ["a", "b", "a"], tag: "x" })), {
      question: "q?",
      mode: "compare",
      top_k: 4,
      document_ids: ["a", "b"],
    });
    assert.equal(buildRequest("q?", "obligations", scope({ kind: "tag", tag: " Andes " })).tag, "andes");
    assert.equal(buildRequest("q?", "obligations", scope({ kind: "category", category: "Contract" })).category, "contract");
    assert.equal(buildRequest("q?", "obligations", scope({ kind: "project", projectId: "p1" })).project_id, "p1");
  });
});

describe("queryTarget", () => {
  it("keeps the default /ask flow: answer mode over all projects calls /api/v1/ask as before", () => {
    assert.equal(usesClassicAsk("answer", scope()), true);
    assert.deepEqual(queryTarget(" ¿Cuántos días de vacaciones? ", "answer", scope()), {
      endpoint: "ask",
      path: "/api/v1/ask",
      body: { question: "¿Cuántos días de vacaciones?", top_k: 6 },
    });
    assert.equal(resultHeading("answer"), "Respuesta fundamentada");
  });

  it("uses /api/v1/ask/multidoc only for another mode or a chosen scope", () => {
    const project = scope({ kind: "project", projectId: "p1" });
    assert.equal(usesClassicAsk("answer", project), false);
    const scoped = queryTarget("multa", "answer", project);
    assert.equal(scoped.endpoint, "multidoc");
    assert.equal(scoped.path, "/api/v1/ask/multidoc");
    assert.deepEqual(scoped.body, { question: "multa", mode: "answer", top_k: 4, project_id: "p1" });
    const docs = queryTarget("multa", "compare", scope({ kind: "documents", documentIds: ["a", "b"] }));
    assert.equal(docs.path, "/api/v1/ask/multidoc");
    assert.equal(resultHeading("compare"), "Comparar");
    assert.equal(resultHeading("obligations"), "Obligaciones");
  });

  it("shows /ask errors as before, translating the codes it knows", () => {
    assert.equal(askErrorMessage("LLM_UNAVAILABLE"), errorMessage("LLM_UNAVAILABLE"));
    assert.equal(askErrorMessage("Pregunta inválida"), "Pregunta inválida");
    assert.equal(askErrorMessage([{ msg: "x" }]), "No se pudo ejecutar la consulta.");
  });
});

describe("toggleDocument", () => {
  it("adds, removes and stops at the limit", () => {
    assert.deepEqual(toggleDocument([], "a"), ["a"]);
    assert.deepEqual(toggleDocument(["a", "b"], "a"), ["b"]);
    const full = Array.from({ length: MAX_SCOPE_DOCUMENTS }, (_, i) => `d${i}`);
    assert.equal(toggleDocument(full, "extra").length, MAX_SCOPE_DOCUMENTS);
  });
});

describe("citations and labels", () => {
  it("links to the cited page of the document", () => {
    assert.equal(citationHref({ document_id: "abc", page: 3 }), "/documents/abc?page=3");
    assert.equal(citationHref({ document_id: "a/b", page: 0 }), "/documents/a%2Fb?page=1");
    assert.equal(citationLabel({ document: "contrato.pdf", page: 2, page_basis: "estimated" }), "contrato.pdf, p.~2");
  });

  it("translates backend codes and contradiction kinds", () => {
    assert.match(errorMessage("SCOPE_TOO_LARGE"), /25 documentos/);
    assert.equal(errorMessage("ALGO_RARO"), "No se pudo ejecutar la consulta.");
    assert.equal(errorMessage(undefined), "No se pudo ejecutar la consulta.");
    assert.equal(contradictionKindLabel("value_mismatch"), "Fechas o cifras distintas");
    assert.equal(contradictionKindLabel("negation"), "Uno lo afirma, otro lo niega");
    assert.match(contradictionKindLabel("model_reported"), /modelo/);
  });
});
