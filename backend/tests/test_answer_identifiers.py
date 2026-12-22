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
    assert answering.identifiers("Ver QK-2290, inv-2026-0042 y ZZ-0000.") == {"qk-2290", "inv-2026-0042", "zz-0000"}
    # Dates, plain numbers, RUT without check letter and hyphenated words are not codes.
    assert answering.identifiers("El 2025-03-14, 77654321-7, bien-estar y 3.000 euros") == set()
    assert "qk-2290" not in answering._answer_terms("El expediente QK-22901 corresponde")


def test_a_code_from_another_sentence_does_not_answer() -> None:
    answers = _answer("¿Qué asunto tiene el expediente QK-2290?")
    assert all("ZX-4471" not in sentence for sentence in answers)


def test_long_hostile_text_is_split_in_linear_time() -> None:
    # Strings that make lookahead or nested-quantifier patterns backtrack (CodeQL py/polynomial-redos).
    for text in ("a" * 200_000, "a" + "-a" * 100_000, "a-" * 100_000 + "!"):
        assert answering.identifiers(text) == set()
