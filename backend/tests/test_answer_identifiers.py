"""Reference codes (QK-2290, INV-2026-0042) count as one whole term when deciding whether a sentence
answers the question. The word tokenizer splits them and drops a short letter part ("QK"), so before
this a question naming a code could abstain although its sentence was retrieved (RAG evaluation,
extended corpus, Dec 2026)."""

from app.ingestion import answering

REGISTRY = [  # registro_expedientes.pdf and the two minutes, as retrieved for the corpus question
    (
        "El expediente ZX-4471 corresponde a la demanda laboral presentada por Industrias Norte.\n"
        "El expediente QK-2290 corresponde al arrendamiento del local de la calle Mayor."
    ),
    "REGISTRO DE EXPEDIENTES\nEste registro enumera los expedientes activos del despacho Boreal Demo.",
    "El expediente MB-1038 corresponde a la reclamación de cantidad contra Transportes Sur.",
    "ACTA DE REUNIÓN DE MARZO\nLa audiencia de juicio del expediente laboral se celebrará el 5 de mayo de 2026.",
    "ACTA DE REUNIÓN DE ABRIL\nLa audiencia de juicio del expediente laboral se celebrará el 9 de junio de 2026.",
]
HITS = [{"text": text, "score": 0.9 - 0.1 * rank} for rank, text in enumerate(REGISTRY)]


def _answer(question: str) -> list[str]:
    return [sentence for sentence, _ in answering._best_sentences(question, HITS, min_coverage=0.5)]


def test_a_question_naming_a_code_is_answered_with_that_codes_sentence() -> None:
    assert _answer("¿Qué asunto tiene el expediente QK-2290?") == [
        "El expediente QK-2290 corresponde al arrendamiento del local de la calle Mayor."
    ]
    assert _answer("¿A qué corresponde el expediente ZX-4471?") == [
        "El expediente ZX-4471 corresponde a la demanda laboral presentada por Industrias Norte."
    ]
    assert _answer("¿Contra quién es la reclamación del expediente MB-1038?") == [
        "El expediente MB-1038 corresponde a la reclamación de cantidad contra Transportes Sur."
    ]


def test_codes_are_whole_case_insensitive_terms_and_need_a_letter_and_a_digit() -> None:
    assert answering.identifiers("Ver QK-2290, inv-2026-0042 y ZZ-0000.") == {"qk2290", "inv20260042", "zz0000"}
    # Dates, plain numbers, RUT without check letter and hyphenated words are not codes.
    assert answering.identifiers("El 2025-03-14, 77654321-7, bien-estar y 3.000 euros") == set()
    assert "qk2290" not in answering._answer_terms("El expediente QK-22901 corresponde")


def test_a_code_from_another_sentence_does_not_answer() -> None:
    answers = _answer("¿Qué asunto tiene el expediente QK-2290?")
    assert all("ZX-4471" not in sentence for sentence in answers)


def test_long_hostile_text_is_split_in_linear_time() -> None:
    # Strings that make lookahead or nested-quantifier patterns backtrack (CodeQL py/polynomial-redos).
    for text in ("a" * 200_000, "a" + "-a" * 100_000, "a-" * 100_000 + "!"):
        assert answering.identifiers(text) == set()


def test_a_rut_with_a_k_check_digit_counts_as_a_code() -> None:
    assert answering.identifiers("RUT 12345678-K y 7654321-k") == {"12345678k", "7654321k"}
    assert answering.identifiers("RUT 77654321-7") == set()  # all digits: a number, not a code


def test_every_spelling_of_a_code_is_the_same_code() -> None:
    for spelling in ("QK-2290", "QK2290", "QK 2290", "QK.2290", "qk-2290"):
        assert answering.identifiers(f"El expediente {spelling} corresponde") == {"qk2290"}, spelling
    assert answering.identifiers("Factura INV/2026/0042") == answering.identifiers("Factura INV-2026-0042")
    # One-word spellings need two digits, so ordinals and paper sizes are not codes.
    assert answering.identifiers("el 1er piso, la 2da vuelta, hoja A4") == set()
    # Lower-case letters followed by a separate number are ordinary words.
    assert answering.identifiers("la sala qk 2290") == set()


def test_a_question_spelling_a_code_differently_is_still_answered() -> None:
    for question in ("¿Qué asunto tiene el expediente QK2290?", "¿Qué asunto tiene el expediente QK 2290?",
                     "¿Qué asunto tiene el expediente QK.2290?"):
        assert _answer(question) == [
            "El expediente QK-2290 corresponde al arrendamiento del local de la calle Mayor."
        ], question


def test_a_differently_spelled_code_is_not_reported_missing_from_the_evidence() -> None:
    from app.rag.entities import missing_terms

    evidence = [text for text in REGISTRY]
    assert missing_terms("¿Qué asunto tiene el expediente QK2290?", evidence) == []
    assert missing_terms("¿Qué asunto tiene el expediente QK-2290?", ["El expediente QK2290 es del local."]) == []
    # A different code is still missing: the system abstains instead of answering about QK-2290.
    assert missing_terms("¿Qué asunto tiene el expediente QK22901?", evidence) == ["QK22901"]


def test_a_code_sharing_only_its_number_does_not_answer() -> None:
    # The number alone ("2290") is not a term of its own, so ZZ-2290 does not pull toward QK-2290.
    hits = [{"text": (
        "El expediente ZZ-2290 corresponde a la venta de maquinaria agrícola.\n"
        "El expediente QK-2290 corresponde al arrendamiento del local de la calle Mayor."
    ), "score": 0.9}] + HITS[1:]
    picked = [s for s, _ in answering._best_sentences("¿Qué asunto tiene el expediente QK-2290?", hits, min_coverage=0.5)]
    assert picked == ["El expediente QK-2290 corresponde al arrendamiento del local de la calle Mayor."]
    only_other = [{"text": "El expediente ZX-2290 corresponde a la venta de maquinaria agrícola.", "score": 0.9}]
    assert answering._best_sentences("¿Qué asunto tiene el expediente QK-2290?", only_other, min_coverage=0.5) == []


def test_only_a_codes_own_parts_are_left_out_of_the_words() -> None:
    terms = answering._answer_terms("Factura INV-2026-0042 de 600 euros")
    assert "inv20260042" in terms and "600" in terms and "euros" in terms
    assert not {"inv", "2026", "0042"} & terms


def test_compact_form_joins_spellings_that_group_the_digits_differently() -> None:
    # Known and accepted: the compact form ignores where the separators fall, so these meet.
    assert answering.identifiers("QK-22-90") == answering.identifiers("QK2-290") == {"qk2290"}
    assert answering.identifiers("INV-20260-042") == answering.identifiers("INV-2026-0042")
    # A period joins too, so an abbreviated article number is a code.
    assert answering.identifiers("según el art.12 del reglamento") == {"art12"}


def test_the_system_abstains_when_only_another_code_with_the_same_number_is_indexed() -> None:
    import uuid

    import pytest

    qdrant_client = pytest.importorskip("qdrant_client")
    from app.ingestion.docxgen import docx_bytes
    from app.ingestion.embeddings import HashingEmbedder
    from app.ingestion.pipeline import IngestionPipeline
    from app.ingestion.vectorstore import QdrantStore
    from app.rag import lexical

    lexical.invalidate()
    store = QdrantStore(qdrant_client.QdrantClient(":memory:"), f"i{uuid.uuid4().hex[:8]}")
    pipeline = IngestionPipeline(store, HashingEmbedder(64), max_chars=500, overlap=0)
    tenant = str(uuid.uuid4())
    pipeline.ingest(tenant_id=tenant, document_id=str(uuid.uuid4()), source_name="registro.docx",
                    content=docx_bytes([["El expediente ZX-2290 corresponde a la venta de maquinaria agrícola."]]))
    try:
        for mode in ("dense", "hybrid"):
            result = answering.answer(pipeline, tenant_id=tenant, question="¿Qué asunto tiene el expediente QK-2290?",
                                      mode=mode)
            assert result.abstained and not result.citations, mode
            found = answering.answer(pipeline, tenant_id=tenant, question="¿Qué asunto tiene el expediente ZX2290?",
                                     mode=mode)
            assert not found.abstained and "ZX-2290" in found.text, mode
    finally:
        lexical.invalidate()


def test_a_spaced_code_keeps_its_letter_suffix_but_an_identity_label_does_not_join() -> None:
    # Mejora 23: «QK 2290-A» was read as the code 2290-A, so it never met QK-2290-A in a document.
    assert answering.identifiers("expediente QK 2290-A") == answering.identifiers("expediente QK-2290-A") == {"qk2290a"}
    # An identity label before the number stays a label: the RUT is 12345678-K, not RUT12345678K.
    assert answering.identifiers("RUT 12.345.678-K") == {"12345678k"}
    assert answering.identifiers("DNI 1234567-X") == {"1234567x"}
    # Known limits, on the safe side: lower case and an abbreviation with a space are not codes here.
    assert answering.identifiers("expediente qk 2290") == set()
    assert answering.identifiers("el art. 12 del reglamento") == set()


def test_a_question_with_a_spaced_suffixed_code_finds_its_sentence() -> None:
    hits = [{"text": "El expediente QK-2290-A corresponde a la ampliación del local de la calle Mayor.", "score": 0.9},
            {"text": "El expediente QK-2290-B corresponde a la reforma de la fachada.", "score": 0.8}]
    picked = [s for s, _ in answering._best_sentences("¿Qué asunto tiene el expediente QK 2290-A?", hits, min_coverage=0.5)]
    assert picked == ["El expediente QK-2290-A corresponde a la ampliación del local de la calle Mayor."]


def test_a_code_whose_letters_are_an_identity_label_stays_apart_when_spaced() -> None:
    # Known limit of mejora 23, kept on purpose: «ID», «CI», «NIT», «NO» and «N» are identity labels, so
    # «ID 2290-A» reads as the number 2290-A and does not meet a document's ID-2290-A. Joining them would turn
    # «CI 12.345.678-9» into a code that no document spells. Written with a hyphen, the code is whole.
    for label in ("ID", "CI", "NIT", "NO", "N"):
        assert answering.identifiers(f"expediente {label} 2290-A") == {"2290a"}
    assert answering.identifiers("expediente ID-2290-A") == {"id2290a"}
    assert answering.identifiers("expediente QK 2290-A") == {"qk2290a"}
