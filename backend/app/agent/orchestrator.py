"""DocMind Assistant anti-hallucination orchestrator.

Flow:
1. Validate org membership, project/document scope, quotas, and AI USD budget.
2. Detect prompt-injection patterns in the question and reload isolated conversation history.
3. Dispatch structured backend tools based on user intent + always enforce evidence retrieval.
4. Filter untrusted active/injected content and redact secret leaks before output.
5. Verify claim citations against backend-supplied sources; abstain naturally when evidence
   is insufficient; expose source contradictions side by side.
6. Persist AES-GCM conversation turns, AI cost telemetry, QueryHistory, and AuditLog.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import conversations, plans, vector_index
from app.agent import cost, tools
from app.api_support import audit
from app.core import settings
from app.models import (
    Conversation,
    ConversationMessage,
    Document,
    DocumentVersion,
    QueryHistory,
    User,
    utcnow,
)
from app.project_access import accessible_project_ids, require_project
from app.rag.memory import (
    build_hybrid_memory,
    consolidate_conversation_memory,
    retrieve_few_shot_examples,
)
from app.rag.safety import detect_prompt_injection, redact_leaked_secrets
from app.rag.verification import verify_grounded
from app.routers.ask import _answer as run_rag_answer
from app.security import ApiPrincipal, membership

logger = logging.getLogger("docmind.agent")

ABSTENTION_ES = (
    "No encuentro informaci\u00f3n suficiente en los documentos disponibles para responder "
    "esa pregunta con seguridad."
)

_SENSITIVE_DELETE_RE = re.compile(r"\b(?:elimina|borra|suprime|delete)\b.*\b(?:documento|archivo|factura|contrato)\b", re.IGNORECASE)


@dataclass
class AgentResult:
    conversation_id: str | None
    seq: int | None
    answer: str
    abstained: bool
    mode: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0


def _merge_citations(buckets: list[list[dict[str, Any]]], limit: int = 10) -> list[dict[str, Any]]:
    seen: set[tuple[str, int, str]] = set()
    merged: list[dict[str, Any]] = []
    for bucket in buckets:
        for c in bucket:
            doc_id = str(c.get("document_id") or "")
            page = int(c.get("page") or 1)
            excerpt = str(c.get("excerpt") or "").strip()
            key = (doc_id, page, excerpt[:80])
            if not doc_id or key in seen:
                continue
            seen.add(key)
            merged.append(
                {
                    "document_id": doc_id,
                    "document": str(c.get("document") or doc_id),
                    "page": page,
                    "chunk_index": int(c.get("chunk_index") or 0),
                    "score": round(float(c.get("score") or 0.0), 4),
                    "excerpt": excerpt[:320],
                }
            )
            if len(merged) >= limit:
                return merged
    return merged


def _detect_intents(question: str) -> set[str]:
    q = question.lower()
    intents: set[str] = set()
    if any(k in q for k in ("iva", "monto", "total", "cuanto", "cuánto", "importe", "suma", "valor", "factura")):
        intents.add("amounts")
    if any(k in q for k in ("vence", "vencimiento", "fecha", "plazo", "vigencia", "caduca", "dias", "días")):
        intents.add("dates")
    if any(k in q for k in ("diferencia", "compara", "comparar", "contradic", "versus", "vs")):
        intents.add("compare")
    if any(k in q for k in ("estado", "procesamiento", "pendiente", "error", "cola", "revisi")):
        intents.add("status")
    if any(k in q for k in ("resume", "resumen", "resumir", "sintetiza")):
        intents.add("summarize")
    if any(k in q for k in ("rut", "entidad", "empresa", "folio", "identificador")):
        intents.add("entities")
    if _SENSITIVE_DELETE_RE.search(q):
        intents.add("propose_delete")
    return intents


def _load_or_create_conversation(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> tuple[Conversation | None, list[dict[str, Any]]]:
    if not isinstance(user, User) or not conversations.enabled():
        return None, []
    if conversation_id is None:
        conv = Conversation(organization_id=org_id, user_id=user.id, project_id=project_id)
        db.add(conv)
        db.flush()
        return conv, []
    existing = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.organization_id == org_id,
            Conversation.user_id == user.id,
        )
    )
    if existing is None:
        raise HTTPException(404, "CONVERSATION_NOT_FOUND")
    conv = existing
    if conv.project_id is not None:
        require_project(db, org_id, user, conv.project_id)
    msgs = db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == conv.id)
        .order_by(ConversationMessage.seq.asc())
    ).all()
    turns: list[dict[str, Any]] = []
    for m in msgs:
        data = conversations.open_turn(org_id, conv.id, m.seq, m.role, m.payload)
        turns.append({"seq": m.seq, "role": m.role, **data})
    return conv, turns


def run_assistant_turn(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    *,
    question: str,
    conversation_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    document_ids: list[uuid.UUID] | None = None,
    top_k: int = 6,
) -> AgentResult:
    cfg = settings()
    if not cfg.feature_agent_enabled:
        raise HTTPException(503, "AGENT_DISABLED")

    membership(org_id, user, db, scope="documents:read")
    plans.check_query_quota(db, org_id)
    cost.enforce_ai_budget(db, org_id)

    visible_projects = accessible_project_ids(db, org_id, user)
    if project_id is not None:
        require_project(db, org_id, user, project_id)
        if project_id not in set(visible_projects):
            raise HTTPException(403, "FORBIDDEN")

    scoped_doc_uuids: list[uuid.UUID] | None = None
    if document_ids:
        valid_docs = db.scalars(
            select(Document.id).where(
                Document.id.in_(document_ids),
                Document.organization_id == org_id,
                Document.deleted_at.is_(None),
                Document.project_id.in_(visible_projects),
            )
        ).all()
        scoped_doc_uuids = list(valid_docs)

    conv, earlier = _load_or_create_conversation(db, org_id, user, conversation_id, project_id)
    effective_project = project_id or (conv.project_id if conv else None)

    injection_detected = detect_prompt_injection(question)
    if injection_detected:
        logger.warning(
            "prompt injection pattern in assistant question",
            extra={"organization_id": str(org_id)},
        )

    intents = _detect_intents(question)
    tool_calls: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    citation_buckets: list[list[dict[str, Any]]] = []
    answer_fragments: list[str] = []
    pending_action_payload: dict[str, Any] | None = None
    plan_notes: list[str] = []
    generative = plans.generative_ask(db, org_id)

    def in_plan(tool: str) -> bool:
        """Whether the plan includes the tool. If not it is skipped, the answer says so and the rest goes on."""
        feature = tools.TOOL_FEATURES[tool]
        if plans.has_feature(db, org_id, feature):
            return True
        tool_calls.append({"tool": tool, "status": "plan_feature_not_included"})
        plan_notes.append(f"Tu plan no incluye esta funci\u00f3n: {plans.FEATURES[feature]}.")
        return False

    # Bounded tool execution respecting agent_max_steps
    max_steps = max(1, min(cfg.agent_max_steps, 6))
    steps_used = 0

    if (
        not injection_detected
        and "propose_delete" in intents
        and scoped_doc_uuids
        and len(scoped_doc_uuids) == 1
        and isinstance(user, User)
    ):
        target_id = scoped_doc_uuids[0]
        target_doc = db.get(Document, target_id)
        if target_doc is not None and target_doc.organization_id == org_id and target_doc.deleted_at is None:
            pending = tools.request_sensitive_action(
                db,
                org_id,
                user,
                conversation_id=conv.id if conv else None,
                tool_name="delete_document",
                arguments={"document_id": str(target_id)},
                summary=f"Eliminar el documento '{target_doc.filename}' de la organizaci\u00f3n.",
            )
            pending_action_payload = {
                "id": str(pending.id),
                "tool_name": pending.tool_name,
                "summary": pending.summary,
                "status": pending.status,
                "expires_at": pending.expires_at.isoformat(),
            }
            tool_calls.append({"tool": "request_sensitive_action", "status": "pending_confirmation"})
            answer_fragments.append(
                f"Esta acci\u00f3n requiere tu confirmaci\u00f3n expl\u00edcita: {pending.summary}"
            )
            steps_used += 1

    if "status" in intents and steps_used < max_steps:
        st = tools.get_processing_status(db, org_id, visible_projects, project_id=effective_project)
        tool_calls.append({"tool": "get_processing_status", "result": st})
        tables.append(
            {
                "title": "Estado actual de documentos y cola",
                "columns": ["Indicador", "Cantidad"],
                "rows": [
                    ["Documentos activos", str(st["total_documents"])],
                    ["Procesados", str(st["completed"])],
                    ["En curso / cola", str(st["queued_or_processing"])],
                    ["Con error", str(st["failed"])],
                    ["Requieren revisi\u00f3n humana", str(st["requires_review"])],
                ],
            }
        )
        answer_fragments.append(
            f"Hay {st['total_documents']} documento(s) accesibles: {st['completed']} completado(s), "
            f"{st['queued_or_processing']} en proceso, {st['failed']} con error y {st['requires_review']} en revisi\u00f3n humana."
        )
        steps_used += 1

    if "amounts" in intents and steps_used < max_steps:
        agg = tools.aggregate_amounts(
            db,
            org_id,
            visible_projects,
            project_id=effective_project,
            document_ids=scoped_doc_uuids,
        )
        tool_calls.append({"tool": "aggregate_amounts", "documents": agg["documents_with_amounts"]})
        if agg["entries"]:
            citation_buckets.append(agg["citations"])
            tables.append(
                {
                    "title": "Montos extra\u00eddos por documento",
                    "columns": ["Documento", "Campo", "Monto", "P\u00e1gina"],
                    "rows": [
                        [e["document"], e["field"], f"{e['amount']:,.2f}", str(e["page"])]
                        for e in agg["entries"]
                    ],
                }
            )
            iva_note = f" (IVA detectado: {agg['sum_iva']:,.2f})" if agg["iva_count"] > 0 else ""
            answer_fragments.append(
                f"Se encontraron montos en {agg['documents_with_amounts']} documento(s), "
                f"con suma verificada de {agg['sum_amounts']:,.2f}{iva_note}."
            )
        steps_used += 1

    if "dates" in intents and steps_used < max_steps:
        dt_res = tools.extract_dates_and_deadlines(
            db,
            org_id,
            visible_projects,
            project_id=effective_project,
            document_ids=scoped_doc_uuids,
        )
        tool_calls.append({"tool": "extract_dates_and_deadlines", "count": len(dt_res["dates"])})
        if dt_res["dates"]:
            citation_buckets.append(dt_res["citations"])
            tables.append(
                {
                    "title": "Fechas y plazos detectados",
                    "columns": ["Documento", "Fecha", "P\u00e1gina"],
                    "rows": [[d["document"], d["date"], str(d["page"])] for d in dt_res["dates"][:12]],
                }
            )
            answer_fragments.append(
                f"Se detectaron {len(dt_res['dates'])} referencia(s) de fechas o vencimientos en los documentos."
            )
        steps_used += 1

    if "compare" in intents and steps_used < max_steps and in_plan("compare_documents"):
        cmp_res = tools.compare_documents_tool(
            db,
            org_id,
            user,
            visible_projects,
            document_ids=scoped_doc_uuids,
            project_id=effective_project,
            topic=question,
        )
        tool_calls.append({"tool": "compare_documents", "compared": cmp_res["compared"]})
        if cmp_res["compared"] >= 2:
            citation_buckets.append(cmp_res["citations"])
            if cmp_res["differences"]:
                rows = []
                for diff in cmp_res["differences"][:10]:
                    row_vals = ", ".join(
                        f"{v['filename']}: {v['value']}" for v in diff.get("values", [])
                    )
                    rows.append([diff["field"], diff["status"], row_vals[:180]])
                tables.append(
                    {
                        "title": "Comparaci\u00f3n entre documentos",
                        "columns": ["Campo", "Estado", "Valores por documento"],
                        "rows": rows,
                    }
                )
            answer_fragments.append(
                f"Se compararon {cmp_res['compared']} documento(s): "
                f"{len(cmp_res['differences'])} campo(s) con diferencias y "
                f"{len(cmp_res['conflicts'])} conflicto(s) textuales detectados."
            )
        steps_used += 1

    if "entities" in intents and steps_used < max_steps and in_plan("identify_entities"):
        ent_res = tools.identify_entities_tool(
            db,
            org_id,
            visible_projects,
            project_id=effective_project,
            document_ids=scoped_doc_uuids,
        )
        tool_calls.append({"tool": "identify_entities", "tax_ids": len(ent_res["tax_ids"])})
        if ent_res["tax_ids"]:
            citation_buckets.append(ent_res["citations"])
            answer_fragments.append(
                "Identificadores/RUT detectados: "
                + ", ".join(f"{t['value']} ({t['document']} p.{t['page']})" for t in ent_res["tax_ids"][:6])
                + "."
            )
        steps_used += 1

    if "summarize" in intents and steps_used < max_steps and in_plan("summarize_document"):
        sum_res = tools.summarize_documents_tool(
            db,
            org_id,
            visible_projects,
            project_id=effective_project,
            document_ids=scoped_doc_uuids,
        )
        tool_calls.append({"tool": "summarize_document", "has_summary": bool(sum_res["summary"])})
        if sum_res["summary"]:
            citation_buckets.append(sum_res["citations"])
            answer_fragments.append(str(sum_res["summary"]))
        steps_used += 1

    # Always run grounded hybrid retrieval to bind answer & catch contradictions
    rag_citations: list[dict[str, Any]] = []
    rag_conflicts: list[dict[str, Any]] = []
    rag_text = ""
    rag_abstained = True

    if vector_index.enabled() and visible_projects:
        memory_text: str | None = None
        examples: list[tuple[str, str]] | None = None
        if conv is not None and isinstance(user, User):
            keep = cfg.conversation_memory_turns * 2
            memory_text = build_hybrid_memory(
                db, org_id, user, conv, earlier, question, recent_window_messages=keep
            )
            examples = retrieve_few_shot_examples(db, org_id, user, question, project_id=effective_project) or None

        def is_live(doc_id_str: str) -> bool:
            try:
                doc_uuid = uuid.UUID(doc_id_str)
            except ValueError:
                return False
            q = select(Document.id).where(
                Document.id == doc_uuid,
                Document.organization_id == org_id,
                Document.deleted_at.is_(None),
                Document.project_id.in_(visible_projects),
            )
            if effective_project is not None:
                q = q.where(Document.project_id == effective_project)
            if scoped_doc_uuids is not None:
                q = q.where(Document.id.in_(scoped_doc_uuids))
            return db.scalar(q) is not None

        scope: dict[str, Any] = (
            {"project_id": str(effective_project)}
            if effective_project is not None
            else {"project_ids": [str(p) for p in visible_projects]}
        )
        if scoped_doc_uuids is not None:
            scope["document_ids"] = [str(d) for d in scoped_doc_uuids]

        rag_res = run_rag_answer(
            vector_index.get_pipeline(),
            generative=generative,
            tenant_id=str(org_id),
            question=question,
            top_k=max(1, min(top_k, 12)),
            is_live=is_live,
            min_coverage=cfg.ask_min_evidence_coverage,
            min_similarity=cfg.ask_min_semantic_similarity,
            memory=memory_text,
            few_shot_examples=examples,
            **scope,
        )
        tool_calls.append({"tool": "search_fragments", "citations": len(rag_res.citations)})
        rag_abstained = bool(rag_res.abstained)
        rag_text = str(rag_res.text or "")
        rag_citations = [
            {
                "document_id": c.document_id,
                "document": c.document,
                "page": c.page,
                "chunk_index": c.chunk_index,
                "score": c.score,
                "excerpt": c.excerpt,
            }
            for c in rag_res.citations
        ]
        rag_conflicts = [c.to_dict() for c in rag_res.conflicts]
        if rag_citations:
            citation_buckets.append(rag_citations)

    all_citations = _merge_citations(citation_buckets)
    if all_citations:
        cite_uuids: list[uuid.UUID] = []
        for c in all_citations:
            try:
                cite_uuids.append(uuid.UUID(str(c["document_id"])))
            except ValueError:
                continue
        ver_map: dict[str, int] = {}
        if cite_uuids:
            ver_rows = db.execute(
                select(DocumentVersion.document_id, func.max(DocumentVersion.version))
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(
                    DocumentVersion.document_id.in_(cite_uuids),
                    Document.organization_id == org_id,
                    Document.deleted_at.is_(None),
                )
                .group_by(DocumentVersion.document_id)
            ).all()
            ver_map = {str(did): int(ver or 1) for did, ver in ver_rows}
        for c in all_citations:
            did_str = str(c["document_id"])
            c["document_version"] = ver_map.get(did_str, 1)
            c["document_url"] = f"/documents/{did_str}?page={int(c.get('page') or 1)}"

    # Strict anti-hallucination gate:
    # - Pending human confirmation or explicit operational status are permitted with real DB facts.
    # - Otherwise, factual answers require at least one real document citation and verified claims.
    has_tool_evidence = bool(all_citations) or bool(pending_action_payload) or ("status" in intents)
    if not rag_abstained and rag_text and rag_citations:
        evidence_texts = [str(c["excerpt"]) for c in all_citations]
        if evidence_texts:
            threshold = cfg.ask_generation_threshold if generative else 0.05
            verdicts = verify_grounded(
                rag_text,
                evidence_texts,
                threshold=threshold,
            )
            verified_claims = [v.claim for v in verdicts if v.supported]
            if verified_claims:
                answer_fragments.append(" ".join(verified_claims))
            elif not generative:
                answer_fragments.append(rag_text)
        elif not generative:
            answer_fragments.append(rag_text)

    if rag_conflicts:
        conflict_notes = []
        for conf in rag_conflicts[:3]:
            srcs = conf.get("sources", [])
            if len(srcs) >= 2:
                conflict_notes.append(
                    f"Discrepancia ({conf.get('kind', 'valor')}): "
                    f"{srcs[0].get('document')} p.{srcs[0].get('page')} frente a "
                    f"{srcs[1].get('document')} p.{srcs[1].get('page')}."
                )
        if conflict_notes:
            answer_fragments.append(" ".join(conflict_notes))

    if not has_tool_evidence or not answer_fragments:
        final_answer = ABSTENTION_ES
        final_abstained = True
        all_citations = []
    else:
        final_answer = redact_leaked_secrets("\n\n".join(answer_fragments))
        final_abstained = False
    if plan_notes:
        final_answer = "\n\n".join([final_answer, *plan_notes])

    # Estimate tokens cleanly for local/mock + configured provider accounting
    prompt_tokens = max(1, len(question.split()) * 2 + sum(len(c["excerpt"].split()) for c in all_citations))
    completion_tokens = max(1, len(final_answer.split()) * 2)
    provider = cfg.llm_provider or "mock"
    model = cfg.gemini_model if provider in ("gemini", "vertex") else (cfg.openai_model if provider == "openai" else provider)

    ev = cost.record_ai_usage(
        db,
        org_id=org_id,
        user_id=user.id if isinstance(user, User) else None,
        conversation_id=conv.id if conv else None,
        provider=provider,
        model=model,
        operation="assistant_chat",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    plans.record_query_usage(db, org_id, tokens=prompt_tokens + completion_tokens)

    masked_q = (
        vector_index.get_pipeline().mask_query(tenant_id=str(org_id), question=question)
        if vector_index.enabled()
        else question
    )
    db.add(
        QueryHistory(
            organization_id=org_id,
            user_id=user.id if isinstance(user, User) else None,
            project_id=effective_project,
            question=masked_q[:500],
            answer_preview=final_answer[:1000],
            abstained=final_abstained,
            mode="agent",
            citations=all_citations,
            document_ids=[c["document_id"] for c in all_citations],
        )
    )

    next_seq: int | None = None
    if conv is not None and isinstance(user, User):
        seq = (earlier[-1]["seq"] if earlier else 0) + 1
        db.add_all(
            [
                ConversationMessage(
                    organization_id=org_id,
                    conversation_id=conv.id,
                    seq=seq,
                    role="user",
                    payload=conversations.seal(org_id, conv.id, seq, "user", {"text": question}),
                ),
                ConversationMessage(
                    organization_id=org_id,
                    conversation_id=conv.id,
                    seq=seq + 1,
                    role="assistant",
                    payload=conversations.seal(
                        org_id,
                        conv.id,
                        seq + 1,
                        "assistant",
                        {
                            "text": final_answer,
                            "abstained": final_abstained,
                            "citations": all_citations,
                            "conflicts": rag_conflicts,
                            "mode": "agent",
                        },
                    ),
                ),
            ]
        )
        conv.updated_at = utcnow()
        next_seq = seq + 1
        if generative:
            try:
                from app.rag.generation import build_generator

                consolidate_conversation_memory(
                    db,
                    org_id,
                    user,
                    conv,
                    earlier,
                    latest_question=question,
                    latest_answer=final_answer,
                    latest_abstained=final_abstained,
                    recent_window_messages=cfg.conversation_memory_turns * 2,
                    generator=build_generator(cfg.llm_provider),
                )
            except Exception as exc:
                logger.debug("agent memory consolidation skipped", extra={"error": type(exc).__name__})

    audit(
        db,
        "assistant.chat",
        "conversation" if conv else "organization",
        str(conv.id if conv else org_id),
        user,
        org_id,
    )
    db.commit()

    return AgentResult(
        conversation_id=str(conv.id) if conv else None,
        seq=next_seq,
        answer=final_answer,
        abstained=final_abstained,
        mode="agent",
        citations=all_citations,
        conflicts=rag_conflicts,
        tool_calls=tool_calls,
        tables=tables,
        pending_action=pending_action_payload,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=round(ev.estimated_cost_microusd / 1_000_000.0, 6),
    )
