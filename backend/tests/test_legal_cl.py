"""Jurídico Chile (DocuMind 2.0, M20). Todos los datos son SINTÉTICOS: nombres, ROL, RIT y RUC inventados
para estas pruebas; no corresponden a causas reales."""

import csv
import io
import time
from datetime import date
from typing import Any

import pytest
from openpyxl import load_workbook

from app import legal_cl, worker
from app.evaluation.pdfgen import digital_pdf


def _text(*lines: str) -> str:
    return "\n".join(lines)


# ----------------------------------------------------------------------------- unit: identifiers --


@pytest.mark.parametrize(
    ("text", "kind", "normalized"),
    [
        ("Causa Rol C-1234-2024 (sintética)", "rol", "C-1234-2024"),
        ("ROL: V-55-2025", "rol", "V-55-2025"),
        ("Rol N° 1234-2023", "rol", "1234-2023"),
        ("ROL Nº 12.345-2023", "rol", "12345-2023"),
        ("Rol Ingreso Corte N° 345-2024", "rol", "345-2024"),
        ("Rol Protección-1234-2024", "rol", "Proteccion-1234-2024"),
        ("Rol Civil-123-2024", "rol", "Civil-123-2024"),
        ("Carátula C-901-2024 sintética", "rol", "C-901-2024"),
        ("RIT O-123-2024", "rit", "O-123-2024"),
        ("RIT: T-12-2025", "rit", "T-12-2025"),
        ("RIT 123-2024", "rit", "123-2024"),
        ("RUC 2410012345-6", "ruc", "2410012345-6"),
        ("RUC 24-4-0012345-K", "ruc", "2440012345-K"),
    ],
)
def test_accepted_case_number_formats(text: str, kind: str, normalized: str) -> None:
    found = legal_cl.find_case_numbers([text])
    assert [(f["kind"], f["normalized"]) for f in found] == [(kind, normalized)]
    item = found[0]
    assert item["page"] == 1 and item["snippet"] in text and item["value"] == item["snippet"]


@pytest.mark.parametrize(
    "text",
    [
        "Rol 1234 sin año",
        "C-1234-24 año de dos cifras",
        "el número 1234-2023 suelto",
        "Rol N° 12-1975 anterior a 1980",
        "RUC 123456789-0 con nueve cifras",
        "X-1-2024 letra que no es de causa civil",
        "RIT O-123",
    ],
)
def test_rejected_case_number_formats(text: str) -> None:
    assert legal_cl.find_case_numbers([text]) == []


def test_courts_parties_and_subject_carry_literal_evidence() -> None:
    page = _text(
        "DOCUMENTO SINTÉTICO DE PRUEBA",
        "PRIMER JUZGADO CIVIL DE SANTIAGO",
        'CARATULADO: "Comercial Ficticia SpA con Inversiones Inventadas Ltda."',
        "MATERIA: Cobro de pesos",
        "DEMANDANTE: Comercial Ficticia SpA, RUT 11.111.111-1",
        "DEMANDADA: Inversiones Inventadas Ltda.",
        "RECURRENTE: Persona Inventada Uno",
        "Se remite a la Iltma. Corte de Apelaciones de Valparaíso y a la Excma. Corte Suprema.",
        "Juzgado de Garantía de Puerto Montt; 2° Juzgado de Letras del Trabajo de San Pedro de la Paz.",
        "Tribunal de Juicio Oral en lo Penal de Temuco y Juzgado de Policía Local de Ñuñoa.",
    )
    courts = legal_cl.find_courts([page])
    names = [c["name"] for c in courts]
    assert names == [
        "1° Juzgado Civil de Santiago",
        "Corte de Apelaciones de Valparaíso",
        "Corte Suprema",
        "Juzgado de Garantía de Puerto Montt",
        "2° Juzgado de Letras del Trabajo de San Pedro de la Paz",
        "Tribunal de Juicio Oral en lo Penal de Temuco",
        "Juzgado de Policía Local de Ñuñoa",
    ]
    assert [c["kind"] for c in courts][:3] == ["civil", "corte_apelaciones", "corte_suprema"]
    for court in courts:
        assert court["snippet"] in page and court["page"] == 1

    parties = legal_cl.find_parties([page])
    by_role = {(p["role"], p["name"]) for p in parties}
    assert ("demandante", "Comercial Ficticia SpA") in by_role
    assert ("demandada", "Inversiones Inventadas Ltda.") in by_role
    assert ("recurrente", "Persona Inventada Uno") in by_role
    assert ("parte_activa_caratula", "Comercial Ficticia SpA") in by_role
    assert ("parte_pasiva_caratula", "Inversiones Inventadas Ltda.") in by_role
    for party in parties:
        assert party["snippet"] in page
        assert party["side"] in ("activa", "pasiva")
        assert "RUT" not in party["name"]

    subjects = legal_cl.find_subjects([page])
    assert [(s["kind"], s["value"], s["snippet"]) for s in subjects] == [
        ("materia", "Cobro de pesos", "MATERIA: Cobro de pesos")
    ]


def test_no_evidence_no_finding() -> None:
    text = "Documento sintético sin datos procesales: un contrato de arriendo de oficina."
    assert legal_cl.analyze_document([text]) == {
        "case_numbers": [], "courts": [], "parties": [], "subjects": [], "deadlines": []
    }


# ------------------------------------------------------------------------------ unit: deadlines --


def test_business_days_skip_sunday_but_count_saturday() -> None:
    # Viernes 13 de marzo de 2026 + 2 días hábiles: sábado 14 (cuenta), domingo 15 (no), lunes 16.
    result = legal_cl.compute_due_date(date(2026, 3, 13), 2, legal_cl.HABILES, legal_cl.RULE_CPC)
    assert result["status"] == legal_cl.CALCULATED
    assert result["due_date"] == "2026-03-16"
    assert result["skipped"] == [{"date": "2026-03-15", "reason": "domingo"}]


def test_business_days_skip_a_known_holiday() -> None:
    # Martes 17 de septiembre de 2024 + 3 hábiles: 18, 19 y 20 son feriados; sábado 21, lunes 23, martes 24.
    result = legal_cl.compute_due_date(date(2024, 9, 17), 3, legal_cl.HABILES, legal_cl.RULE_CPC)
    assert result["due_date"] == "2024-09-24"
    assert [s["date"] for s in result["skipped"]] == ["2024-09-18", "2024-09-19", "2024-09-20", "2024-09-22"]
    assert result["skipped"][0]["reason"] == "Independencia Nacional"
    # Glorias Navales 2026 (jueves 21 de mayo): miércoles 20 + 1 hábil = viernes 22.
    assert legal_cl.compute_due_date(date(2026, 5, 20), 1, legal_cl.HABILES, legal_cl.RULE_CPC)["due_date"] == (
        "2026-05-22"
    )


def test_dates_outside_the_holiday_table_are_not_computable() -> None:
    before = legal_cl.compute_due_date(date(2023, 12, 20), 5, legal_cl.HABILES, legal_cl.RULE_CPC)
    assert before["status"] == legal_cl.NOT_COMPUTABLE and before["due_date"] is None
    assert "no calculable" in before["reason"]
    after = legal_cl.compute_due_date(date(2027, 12, 28), 10, legal_cl.HABILES, legal_cl.RULE_CPC)
    assert after["status"] == legal_cl.NOT_COMPUTABLE and after["due_date"] is None


def test_penal_days_are_calendar_days_extended_past_a_holiday() -> None:
    # CPP art. 14: 15 de marzo de 2024 + 2 días corridos = domingo 17 → lunes 18.
    result = legal_cl.compute_due_date(date(2024, 3, 15), 2, legal_cl.CORRIDOS, legal_cl.RULE_CPP)
    assert result["due_date"] == "2024-03-18"
    page = _text(
        "Juzgado de Garantía de Temuco. RIT O-77-2024 (sintético).",
        "Temuco, 15 de marzo de 2024.",
        "Téngase presente. Se cita a las partes dentro de segundo día.",
    )
    [deadline] = legal_cl.find_deadlines([page], court_kinds=["garantia"])
    assert deadline["rule"] == legal_cl.RULE_CPP and deadline["day_type"] == legal_cl.CORRIDOS
    assert deadline["due_date"] == "2024-03-18"


def test_only_the_heading_court_makes_a_deadline_criminal() -> None:
    page = _text(
        "1° Juzgado Civil de Santiago. Rol C-12-2024 (sintético).",
        "Santiago, 15 de marzo de 2024.",
        "Se oficia al Juzgado de Garantía de Temuco. Traslado por 2 días.",
    )
    [deadline] = legal_cl.analyze_document([page])["deadlines"]
    # Civil court heads the document: business days. Viernes 15 + 2 hábiles: sábado 16, lunes 18.
    assert deadline["rule"] == legal_cl.RULE_CPC and deadline["due_date"] == "2024-03-18"


def test_holiday_table_spot_checks() -> None:
    # Viernes 17 de septiembre de 2027 es feriado adicional; el sábado 26 de octubre de 2024 (elecciones en
    # dos días) no lo fue, solo el domingo 27.
    assert not legal_cl.is_business_day(date(2027, 9, 17))
    assert legal_cl.is_business_day(date(2024, 10, 26))
    assert not legal_cl.is_business_day(date(2024, 10, 27))
    assert legal_cl.is_business_day(date(2026, 12, 26))  # sábado: cuenta para el art. 66 CPC
    assert all(legal_cl.TABLE_START <= day <= legal_cl.TABLE_END for day in legal_cl.HOLIDAYS)


def test_xlsx_export_strips_illegal_characters_before_neutralizing() -> None:
    from app.routers import legal_cl as legal_router

    row = {
        "due_date": None, "days_remaining": None, "status": "sin_fecha_base", "phrase": "traslado por 6 días",
        "days": 6, "day_type": "habiles", "rule": "cpc_art_66", "base_date": None, "base_kind": None,
        "project_name": "\x02+proyecto", "filename": "a.pdf", "page": 1,
        "context": "\x01=HYPERLINK(\"http://example.com\",\"x\")", "reason": None, "warnings": [],
    }
    response = legal_router._export([row], "xlsx")
    sheet = load_workbook(io.BytesIO(response.body)).active
    assert sheet is not None
    values = [[c.value for c in r] for r in sheet.iter_rows()]
    header, data = values[1], values[2]
    assert data[header.index("fragmento")] == "'=HYPERLINK(\"http://example.com\",\"x\")"
    assert data[header.index("proyecto")] == "'+proyecto"


def test_xlsx_export_drops_noncharacters_and_lone_surrogates() -> None:
    from app.routers import legal_cl as legal_router

    row = {
        "due_date": None, "days_remaining": None, "status": "sin_fecha_base", "phrase": "plazo\uffff",
        "days": 6, "day_type": "habiles", "rule": "cpc_art_66", "base_date": None, "base_kind": None,
        "project_name": "\ufffeproyecto", "filename": "a\ud800.pdf", "page": 1,
        "context": "\uffff=1+1", "reason": None, "warnings": [],
    }
    response = legal_router._export([row], "xlsx")
    sheet = load_workbook(io.BytesIO(response.body)).active
    assert sheet is not None
    values = [[c.value for c in r] for r in sheet.iter_rows()]
    header, data = values[1], values[2]
    assert data[header.index("proyecto")] == "proyecto"
    assert data[header.index("fragmento")] == "'=1+1"


def test_deadline_phrases_and_base_dates() -> None:
    pages = [
        _text(
            "RESOLUCIÓN SINTÉTICA DE PRUEBA",
            "Santiago, quince de marzo de dos mil veinticuatro.",
            "A lo principal, téngase por interpuesta la demanda. Traslado por 6 días.",
            "Contéstese dentro de tercero día hábil.",
            "Acompáñense antecedentes en el plazo de diez (10) días corridos.",
            "Notifíquese.",
            "En Santiago, a 18 de marzo de 2024, notifiqué por cédula a la demandada.",
        )
    ]
    deadlines = legal_cl.find_deadlines(pages)
    summary = [(d["phrase"], d["days"], d["day_type"], d["base_kind"], d["base_date"], d["due_date"])
               for d in deadlines]
    assert summary == [
        ("Traslado por 6 días", 6, "habiles", "notificacion", "2024-03-18", "2024-03-25"),
        ("dentro de tercero día hábil", 3, "habiles", "notificacion", "2024-03-18", "2024-03-21"),
        ("plazo de diez (10) días corridos", 10, "corridos", "notificacion", "2024-03-18", "2024-03-28"),
    ]
    first = deadlines[0]
    assert first["base_evidence"]["snippet"] == "18 de marzo de 2024, notifiqué"
    assert first["needs_human_review"] is True and "No es asesoría legal" in first["disclaimer"]
    assert first["snippet"] in pages[0] and first["in_resolution"] is True


def test_resolution_date_is_used_with_a_warning_when_no_notification() -> None:
    page = "Valparaíso, 3 de abril de 2025.\nProveyendo el escrito, dentro de quinto día acompañe poder."
    [deadline] = legal_cl.find_deadlines([page])
    assert deadline["base_kind"] == "resolucion" and deadline["base_date"] == "2025-04-03"
    # Jueves 3 + 5 hábiles: 4, 5 (sábado), 7, 8, 9 (el domingo 6 no cuenta).
    assert deadline["due_date"] == "2025-04-09"
    assert any("notificación" in w for w in deadline["warnings"])


def test_deadline_without_base_date_has_no_due_date_and_says_why() -> None:
    page = "Escrito sintético: solicito se tenga presente que el traslado por 6 días está pendiente."
    [deadline] = legal_cl.find_deadlines([page])
    assert deadline["status"] == legal_cl.NO_BASE and deadline["due_date"] is None
    assert deadline["base_date"] is None and deadline["reason"]
    assert deadline["needs_human_review"] is True


def test_several_distinct_dates_without_one_near_the_deadline_are_ambiguous() -> None:
    pages = [
        "Santiago, 4 de marzo de 2024.\nTéngase presente.",
        "Santiago, 9 de abril de 2024.\nTéngase presente.",
        "Resolución sintética: traslado por 6 días.",
    ]
    deadline = legal_cl.find_deadlines(pages)[0]
    assert deadline["status"] == legal_cl.NO_BASE and "varias fechas" in deadline["reason"]


def test_deadline_dated_outside_the_table_is_reported_not_computable() -> None:
    page = "Santiago, 10 de enero de 2023.\nTraslado por 6 días."
    [deadline] = legal_cl.find_deadlines([page])
    assert deadline["status"] == legal_cl.NOT_COMPUTABLE and deadline["due_date"] is None
    assert deadline["base_date"] == "2023-01-10"


def test_aggregate_reports_a_rol_conflict_between_two_documents() -> None:
    docs = [
        {"document_id": "d1", "filename": "a.pdf", **legal_cl.analyze_document(["Rol C-1111-2024"])},
        {"document_id": "d2", "filename": "b.pdf", **legal_cl.analyze_document(["Rol C-2222-2024"])},
        {"document_id": "d3", "filename": "c.pdf", **legal_cl.analyze_document(["Rol C-1111-2024"])},
    ]
    case = legal_cl.aggregate_case(docs)
    assert case["identifiers"]["rol"]["normalized"] == "C-1111-2024"
    assert case["identifiers"]["rol"]["document_count"] == 2
    [conflict] = case["conflicts"]
    assert conflict["kind"] == "rol"
    assert [v["normalized"] for v in conflict["values"]] == ["C-1111-2024", "C-2222-2024"]
    assert conflict["values"][1]["sources"][0]["document_id"] == "d2"
    # The same two ROL inside one document is not a conflict between documents.
    single = legal_cl.aggregate_case([{"document_id": "d1", "filename": "a.pdf",
                                       **legal_cl.analyze_document(["Rol C-1-2024 y Rol C-2-2024"])}])
    assert single["conflicts"] == []


_N = legal_cl.MAX_PAGE_CHARS
ATTACKS = {
    "rol": "Rol N° " * (_N // 7),
    "rol_numbers": "Rol 1-2024 " * (_N // 11),
    "rol_spaces": "rol" + " " * _N,
    "rit": "RIT O-" * (_N // 6),
    "ruc": "RUC 1234567890" * (_N // 14),
    "dashes": "1-" * (_N // 2),
    "dentro": "dentro de " * (_N // 10),
    "ordinal": "dentro de quinto " * (_N // 17),
    "plazo": "plazo de diez (10) " * (_N // 19),
    "court": "Juzgado de " * (_N // 11),
    "city": "Juzgado Civil de " + "A" * _N,
    "dates": "15 de marzo de 2024 notificado " * (_N // 31),
    "party": "\nDEMANDANTE: " * (_N // 13),
    "party_long": "DEMANDANTE: " + "x" * _N,
    "caratula": "caratulado X" + " con" * (_N // 4),
    "header": "Santiago, " * (_N // 10),
    "newlines": "\n" * _N,
    "mixed": "dentro de quinto día notificado 15/03/2024 Rol C-1-2024 " * (_N // 55),
}


@pytest.mark.parametrize("name", sorted(ATTACKS))
def test_regexes_stay_linear_on_long_attack_strings(name: str) -> None:
    text = ATTACKS[name]
    started = time.perf_counter()
    legal_cl.analyze_document([text])  # one page at the per-page cap
    assert time.perf_counter() - started < 0.5


def test_page_text_is_capped() -> None:
    long_tail = "x" * legal_cl.MAX_PAGE_CHARS + " Rol C-5-2024"
    assert legal_cl.find_case_numbers([long_tail]) == []


# ------------------------------------------------------------------------------------------ API --

CASE_A = [
    "DOCUMENTO SINTÉTICO DE PRUEBA",
    "1° Juzgado Civil de Santiago",
    "ROL: C-1234-2024",
    'CARATULADO: "Comercial Ficticia SpA con Inversiones Inventadas Ltda."',
    "MATERIA: Cobro de pesos",
    "DEMANDANTE: Comercial Ficticia SpA",
    "DEMANDADO: Inversiones Inventadas Ltda.",
    "Santiago, quince de marzo de dos mil veinticuatro.",
    "A lo principal, téngase por interpuesta la demanda. Traslado por 6 días.",
    "En Santiago, a 18 de marzo de 2024, notifiqué por cédula a la demandada.",
]
CASE_B = [
    "ESCRITO SINTÉTICO DE PRUEBA",
    "1° Juzgado Civil de Santiago",
    "ROL: C-9876-2024",
    "Santiago, 2 de mayo de 2024.",
    "Proveyendo, dentro de quinto día acompáñese el documento.",
]


def _upload(acct: Any, project: str, lines: list[str], filename: str) -> str:
    up = acct.upload(project, digital_pdf([lines]), filename).json()
    worker.process_document.run(up["job_id"])  # type: ignore[attr-defined]
    return str(up["document_id"])


def _case(acct: Any, project: str, org: str | None = None, headers: Any = None) -> Any:
    return acct.client.get(
        f"/api/v1/legal/cl/projects/{project}/case?organization_id={org or acct.org}",
        headers=headers or acct.headers,
    )


def _deadlines(acct: Any, query: str = "", org: str | None = None, headers: Any = None) -> Any:
    return acct.client.get(
        f"/api/v1/legal/cl/deadlines?organization_id={org or acct.org}{query}", headers=headers or acct.headers
    )


def test_case_endpoint_aggregates_with_evidence_and_reports_conflicts(client: Any, register: Any) -> None:
    acct = register("estudio")
    project = acct.project("expediente-sintetico")
    doc_a = _upload(acct, project, CASE_A, "demanda.pdf")
    doc_b = _upload(acct, project, CASE_B, "escrito.pdf")

    response = _case(acct, project)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["documents_analyzed"] == 2 and body["needs_human_review"] is True
    assert body["project_name"] == "expediente-sintetico"
    rol = body["identifiers"]["rol"]
    assert rol["normalized"] in ("C-1234-2024", "C-9876-2024")
    [conflict] = body["conflicts"]
    assert conflict["kind"] == "rol"
    by_value = {v["normalized"]: v["sources"] for v in conflict["values"]}
    assert by_value["C-1234-2024"][0]["document_id"] == doc_a
    assert by_value["C-9876-2024"][0]["document_id"] == doc_b
    source = by_value["C-1234-2024"][0]
    assert source["page"] == 1 and source["snippet"] == "ROL: C-1234-2024" and source["filename"] == "demanda.pdf"
    courts = body["courts"]
    assert courts[0]["name"] == "1° Juzgado Civil de Santiago" and courts[0]["document_count"] == 2
    roles = {(p["role"], p["name"]) for p in body["parties"]}
    assert ("demandante", "Comercial Ficticia SpA") in roles
    assert ("demandado", "Inversiones Inventadas Ltda.") in roles
    assert body["subjects"][0]["value"] == "Cobro de pesos"

    # A deleted document no longer counts: the conflict disappears.
    deleted = client.delete(f"/api/v1/documents/{doc_b}?organization_id={acct.org}", headers=acct.headers)
    assert deleted.status_code in (200, 204), deleted.text
    after = _case(acct, project).json()
    assert after["documents_analyzed"] == 1 and after["conflicts"] == []
    assert after["identifiers"]["rol"]["normalized"] == "C-1234-2024"


def test_deadlines_are_sorted_filtered_and_exclude_deleted(client: Any, register: Any) -> None:
    acct = register("plazos")
    project = acct.project("expediente")
    other = acct.project("otro")
    _upload(acct, project, CASE_A, "demanda.pdf")
    doc_b = _upload(acct, other, CASE_B, "escrito.pdf")
    _upload(acct, project, ["Escrito sintético: el traslado por 6 días sigue pendiente."], "sinfecha.pdf")

    body = _deadlines(acct).json()
    assert body["needs_human_review"] is True and body["holiday_table"] == {"from": "2024-01-01", "to": "2027-12-31"}
    items = body["items"]
    assert [(i["filename"], i["due_date"]) for i in items] == [
        ("demanda.pdf", "2024-03-25"),
        ("escrito.pdf", "2024-05-08"),  # jueves 2 + 5 hábiles: 3, 4 (sábado), 6, 7, 8; el domingo 5 no cuenta
        ("sinfecha.pdf", None),
    ]
    assert items[0]["days_remaining"] == (date(2024, 3, 25) - date.fromisoformat(body["as_of"])).days
    assert items[2]["status"] == "sin_fecha_base" and items[2]["reason"]
    assert items[1]["project_name"] == "otro" and items[1]["base_kind"] == "resolucion"

    one_project = _deadlines(acct, f"&project_id={project}").json()["items"]
    assert {i["filename"] for i in one_project} == {"demanda.pdf", "sinfecha.pdf"}
    in_range = _deadlines(acct, "&date_from=2024-04-01&date_to=2024-12-31").json()["items"]
    assert [i["filename"] for i in in_range] == ["escrito.pdf"]
    assert _deadlines(acct, "&date_from=2024-05-01&date_to=2024-04-01").status_code == 422

    client.delete(f"/api/v1/documents/{doc_b}?organization_id={acct.org}", headers=acct.headers)
    assert "escrito.pdf" not in {i["filename"] for i in _deadlines(acct).json()["items"]}


def test_deadline_export_neutralizes_formulas_and_is_audited(client: Any, register: Any) -> None:
    acct = register("export")
    project = acct.project()
    _upload(acct, project, ['=HYPERLINK("http://example.com","x")', "Santiago, 2 de mayo de 2024.",
                            "Traslado por 6 días."], "=formula.pdf")

    csv_response = _deadlines(acct, "&format=csv")
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(csv_response.text)))
    assert "No es asesoría legal" in rows[0][0]
    header, data = rows[1], rows[2]
    assert header[0] == "vencimiento" and data[0] == "2024-05-09"
    context = data[header.index("fragmento")]
    assert context.startswith("'=HYPERLINK")
    assert data[header.index("documento")].startswith("'=")

    xlsx = _deadlines(acct, "&format=xlsx")
    assert xlsx.status_code == 200
    sheet = load_workbook(io.BytesIO(xlsx.content)).active
    assert sheet is not None
    values = [[c.value for c in row] for row in sheet.iter_rows()]
    assert values[1][0] == "vencimiento"
    assert str(values[2][values[1].index("fragmento")]).startswith("'=HYPERLINK")

    logs = client.get(f"/api/v1/audit-logs?organization_id={acct.org}", headers=acct.headers).json()
    actions = [log["action"] for log in logs]
    assert "legal.cl.deadlines.export" in actions


def test_invisible_project_is_404_and_organizations_are_isolated(client: Any, register: Any) -> None:
    victim = register("victima")
    project = victim.project("secreto")
    doc = _upload(victim, project, CASE_A, "demanda.pdf")
    attacker = register("atacante")
    attacker_project = attacker.project()

    # Another organization's project through the attacker's own organization: 404, same as a missing one.
    assert _case(attacker, project).status_code == 404
    assert _case(attacker, doc).status_code == 404
    assert _deadlines(attacker, f"&project_id={project}").status_code == 404
    # Naming the victim's organization: 403 before anything is read.
    assert _case(attacker, project, org=victim.org).status_code == 403
    assert _deadlines(attacker, org=victim.org).status_code == 403
    assert _deadlines(attacker, "&format=csv", org=victim.org).status_code == 403
    # The attacker's own views never contain the victim's documents.
    assert _case(attacker, attacker_project).json()["documents_analyzed"] == 0
    assert _deadlines(attacker).json()["items"] == []

    # A member of the victim's organization without a grant on the project does not see it either.
    added = client.post(
        f"/api/v1/members?organization_id={victim.org}&email={attacker.email}&role=MEMBER", headers=victim.headers
    )
    assert added.status_code in (200, 201), added.text
    assert _case(attacker, project, org=victim.org).status_code == 404
    assert _deadlines(attacker, org=victim.org).json()["items"] == []
    assert _case(victim, project).status_code == 200


def test_api_key_needs_the_export_scope_for_files(client: Any, register: Any) -> None:
    acct = register("claves")
    project = acct.project()
    _upload(acct, project, CASE_A, "demanda.pdf")
    created = client.post(
        f"/api/v1/api-keys?organization_id={acct.org}&name=lectura", json=["documents:read"], headers=acct.headers
    )
    assert created.status_code in (200, 201), created.text
    key = {"Authorization": f"Bearer {created.json()['key']}"}
    assert _deadlines(acct, headers=key).status_code == 200
    assert _deadlines(acct, "&format=csv", headers=key).status_code == 403


def test_evidenced_extraction_snippets_add_findings_the_page_scan_missed() -> None:
    from types import SimpleNamespace

    from app.routers import legal_cl as legal_router

    analysis = legal_cl.analyze_document(["Rol C-1234-2024 (sintético)"])
    fields = [SimpleNamespace(name="rol_causa", page_number=2, source_text="RIT O-55-2025 sintético")]
    legal_router._merge_field_findings(analysis, fields)  # type: ignore[arg-type]
    rit = [n for n in analysis["case_numbers"] if n["kind"] == "rit"]
    assert rit and rit[0]["page"] == 2 and rit[0]["origin"] == "extraction_field"
    # A snippet already found on the same page is not added twice.
    again = [SimpleNamespace(name="rol", page_number=1, source_text="Rol C-1234-2024 (sintético)")]
    legal_router._merge_field_findings(analysis, again)  # type: ignore[arg-type]
    assert len([n for n in analysis["case_numbers"] if n["normalized"] == "C-1234-2024"]) == 1
