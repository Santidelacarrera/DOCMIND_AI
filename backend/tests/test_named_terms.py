"""The named-term guard behind the assistant's abstention (app.rag.entities): a question that names something
the retrieved evidence never mentions is not answered from that evidence (mejora 32)."""

from app.rag.entities import absent_terms, missing_terms, named_terms


def test_capitalised_words_inside_a_sentence_and_identifiers_are_named() -> None:
    assert named_terms("What is the retention period for Halxanx logs?") == ["Halxanx"]
    assert named_terms("Does the vault use AES-256 or ISO27001 controls?") == ["AES-256", "ISO27001"]
    # The first word of a sentence is capitalised by grammar, not by choice.
    assert named_terms("Retention is how long? Halxanx keeps logs.") == []
    assert named_terms("Explain the problem. Contracts expire when?") == []
    # Lowercase words never count, so a paraphrase cannot trigger the guard.
    assert named_terms("what cipher protects the backups?") == []


def test_repeated_names_are_listed_once_in_order() -> None:
    assert named_terms("Does Acme bill Boreal, and does Boreal pay Acme?") == ["Acme", "Boreal"]


def test_plural_and_singular_forms_of_a_name_count_as_present() -> None:
    assert absent_terms(["Policies"], ["The policy covers every office."]) == []
    assert absent_terms(["Invoice"], ["Both invoices were paid."]) == []
    assert absent_terms(["Batteries"], ["The battery lasts a day."]) == []
    assert absent_terms(["Boxes"], ["Each box holds ten units."]) == []
    # Not a stemmer: one name is not another that merely starts the same way.
    assert absent_terms(["Halxan"], ["Halxanx keeps logs for a year."]) == ["Halxan"]


def test_every_part_of_a_multi_word_name_must_be_present() -> None:
    assert absent_terms(["Boreal Pruebas"], ["Boreal Demo signed the contract."]) == ["Boreal Pruebas"]
    assert absent_terms(["Boreal Pruebas"], ["Boreal Pruebas S.A. signed the contract."]) == []


def test_a_name_the_evidence_lacks_is_reported_and_one_it_has_is_not() -> None:
    evidence = ["Halxanx keeps audit logs for 400 days.", "Backups run nightly."]
    assert missing_terms("How long does Halxanx keep logs?", evidence) == []
    assert missing_terms("How long does Quorvia keep logs?", evidence) == ["Quorvia"]
    assert missing_terms("How long are logs kept?", evidence) == []  # names nothing: not checked here


def test_alias_declarations_for_other_names_do_not_rescue_a_missing_one() -> None:
    evidence = [
        'Alpha Corp (hereinafter, "Provider") sells hardware. Beta Corp (hereinafter, "Provider") sells software.',
    ]
    assert missing_terms("What does Gamma sell?", evidence) == ["Gamma"]
    assert missing_terms("What does Alpha Corp sell?", evidence) == []


def test_an_alias_resolves_only_when_its_entity_is_in_the_evidence() -> None:
    declaration = 'Industrias Valdivia S.A. (en adelante, "IVSA") suministra equipos médicos.'
    assert missing_terms("¿Qué suministra IVSA?", ["Industrias Valdivia S.A. suministra bombas.", declaration]) == []
    # The declaration alone mentions the entity, so the alias resolves; without any declaration it does not.
    assert missing_terms("¿Qué suministra IVSA?", [declaration]) == []
    assert missing_terms("¿Qué suministra IVSA?", ["Equipos médicos de otro proveedor."]) == ["IVSA"]


def test_a_name_that_opens_the_question_counts_when_a_comma_follows_it() -> None:
    # QA on #169: a name opening the question was read as grammar.
    assert named_terms("Quorvia, ¿cuánto guarda?") == ["Quorvia"]
    assert named_terms("Bueno, ¿y Quorvia?") == ["Quorvia"]
    assert missing_terms("Quorvia, ¿cuánto guarda?", ["Halxanx guarda los logs 400 días."]) == ["Quorvia"]
    # Greetings and connectors before a comma are not names.
    for question in ["Hola, ¿qué plazo tiene?", "Oye, ¿cuánto dura?", "Perdón, ¿quién aprueba?", "Ojo, ¿vence hoy?"]:
        assert named_terms(question) == [], question


def test_a_question_that_opens_with_a_verb_names_nothing() -> None:
    # QA on #177: "¿Incluye...?" must not read as a name, or ordinary questions would end in abstentions.
    evidence = ["El contrato de mantenimiento cubre repuestos y mano de obra por doce meses.", "Halxanx guarda logs."]
    for question in ["¿Incluye el contrato los repuestos?", "¿Aplica la garantía a los equipos?",
                     "¿Cubre daños por agua?", "¿Vence pronto el contrato?", "¿Sabes cuánto dura?",
                     "¿Conoces el plazo?", "¿Cuenta con soporte nocturno?", "¿Requiere firma del gerente?",
                     "¿Permite teletrabajo?", "¿Existen contratos vencidos?", "¿Cuánto guarda Halxanx?"]:
        assert named_terms(question) in ([], ["Halxanx"]), question
        assert missing_terms(question, evidence) == [], question
    # Known limit: without a comma, a name opening the question is read as grammar too.
    assert named_terms("¿Quorvia guarda logs?") == []
    assert named_terms("Quorvia keeps logs for how long?") == []


def test_the_evaluation_questions_gain_no_named_term_from_their_first_word() -> None:
    """Every question of the RAG corpus opens with an interrogative or a preposition: none of them may turn
    into an abstention because of this rule."""
    import json
    from pathlib import Path

    corpus = Path(__file__).resolve().parents[1] / "eval_corpus"
    for name in ["rag_questions.json", "rag_questions_extended.json", "rag_questions_paraphrases.json"]:
        data = json.loads((corpus / name).read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else data.get("questions", [])
        for item in items:
            question = item["question"]
            first = question.lstrip("¿¡ ").split()[0].strip(",")
            assert first not in named_terms(question), question
