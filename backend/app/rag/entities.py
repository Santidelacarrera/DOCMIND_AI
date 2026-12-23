"""Does the evidence mention what the question is about? (ported from ContextRAG_Engine ``verification/entities.py``)

NLI answers "is this claim supported by this passage". It does not answer "is this passage about what was asked": asked
about a service that is not indexed, a system can return a faithful statement about a different service. This module is
the cheap, deterministic guard for that case. It extracts the *named terms* of a question and reports those that appear
nowhere in the evidence.

A named term is a surface form the asker chose deliberately:

* a capitalised word that is not the first word of a sentence ("... for Halxanx logs?"),
* a capitalised first word followed by a comma ("Quorvia, ¿cuánto guarda?"), unless it is a common way to open a
  sentence (greetings, connectors and the like: ``_OPENERS``), or
* an identifier containing a digit ("AES-256", "ISO27001", "v2.1").

Lowercase words are never named terms, so paraphrases and synonyms ("cipher" for "algorithm") cannot trigger it.

Known limits, stated plainly. A name that opens a sentence without a comma after it ("¿Quorvia guarda logs?",
"Quorvia keeps logs?") is read as grammar, not as a name: a question opening with a verb ("¿Incluye...", "¿Cubre...")
looks the same, and counting those would make the assistant abstain on ordinary questions. It works on surface forms: an alias the documents use instead of the name in the question
("the ticket system" for "Jira") makes it abstain, and a question that names nothing is never checked, so a wrong
attribute or a wrong relation is not caught here. It reduces one specific failure; it does not make answers correct.
"""
import re
from collections.abc import Iterable

from app.rag.text import STOPWORDS, ends_with_break, reference_codes, tokenize

_WORD = re.compile(r"[^\W_][\w\-.]*", re.UNICODE)
_ENDS_SENTENCE = re.compile(r"[.!?:;]$")

# Capitalised words that often open a sentence for grammar's sake: a first word on this list is never a name.
_OPENERS = frozenset(["qué", "que", "cuál", "cuáles", "cual", "cuales", "cuánto", "cuánta", "cuántos", "cuántas", "cuanto", "cuanta", "cuantos", "cuantas", "cuándo", "cuando", "dónde", "donde", "adónde", "adonde", "cómo", "como", "quién", "quiénes", "quien", "quienes", "cada", "desde", "hasta", "hacia", "contra", "durante", "entre", "sin", "sobre", "tras", "según", "mediante", "ante", "bajo", "hay", "existe", "existen", "está", "están", "esta", "estan", "era", "eran", "tiene", "tienen", "tengo", "puede", "pueden", "puedes", "podría", "podrías", "debo", "debe", "deben", "debería", "deberían", "necesito", "hace", "hacen", "me", "te", "nos", "le", "les", "mi", "mis", "tu", "tus", "nuestro", "nuestra", "además", "entonces", "también", "tampoco", "luego", "ahora", "primero", "finalmente", "bueno", "oye", "hola", "buenas", "buenos", "gracias", "favor", "perdón", "disculpa", "ojo", "mira", "pregunta", "consulta", "duda", "sí", "si", "no", "ok", "vale", "ya", "aún", "todavía", "algún", "alguna", "algunos", "algunas", "cualquier", "otro", "otra", "otros", "otras", "todo", "toda", "todos", "todas", "mismo", "misma", "este", "esta", "estos", "estas", "ese", "esa", "esos", "esas", "aquel", "aquella", "explica", "explícame", "dime", "dame", "resume", "indica", "muestra", "lista", "busca", "compara", "what", "which", "who", "whom", "whose", "when", "where", "why", "how", "does", "do", "did", "can", "could", "should", "would", "will", "is", "are", "was", "were", "has", "have", "had", "please", "hi", "hello", "hey", "thanks", "also", "so", "then", "now", "well", "yes", "no", "ok", "okay", "however", "first", "finally", "list", "show", "explain", "tell", "give", "compare", "summarize", "find", "any", "some", "every", "each", "this", "that", "these", "those", "there"])


def _is_identifier(word: str) -> bool:
    return any(ch.isdigit() for ch in word) and any(ch.isalpha() for ch in word)


def _classify(question: str) -> list[tuple[str, bool]]:
    """(word, is_named) for every word of the question; connectors are kept so phrases can span them."""
    out: list[tuple[str, bool]] = []
    prev_end, prev_raw = 0, ""
    for i, m in enumerate(_WORD.finditer(question)):
        raw = m.group()
        word = raw.strip(".-")
        before = question[prev_end:m.start()]
        # the previous word may carry its own full stop ("problem."), which the pattern keeps as part of the word
        sentence_initial = i == 0 or ends_with_break(before, ".!?¿¡:;") or bool(_ENDS_SENTENCE.search(prev_raw))
        prev_end, prev_raw = m.end(), raw
        if not word:
            continue
        if sentence_initial and word[0].isupper() and word.lower() not in _OPENERS:
            # Grammar capitalises a first word; a comma after it ("Quorvia, ¿...?") says the asker chose it.
            # An opening "¿" does not: "¿Incluye...?" and "¿Quorvia guarda...?" cannot be told apart from the text.
            sentence_initial = not question[m.end():m.end() + 2].lstrip().startswith(",")
        named = word.lower() not in STOPWORDS and ((word[0].isupper() and not sentence_initial) or _is_identifier(word))
        out.append((word, named))
    return out


def named_terms(question: str) -> list[str]:
    """Named terms of ``question`` in order of appearance, without duplicates."""
    terms: list[str] = []
    for word, named in _classify(question):
        if named and word not in terms:
            terms.append(word)
    return terms


def _variants(token: str) -> set[str]:
    """The token and its plural/singular forms. Deliberately not a stemmer: "halxan" must not match "halxanx"."""
    out = {token, token + "s", token + "es"}
    if token.endswith("ies") and len(token) > 4:
        out.add(token[:-3] + "y")
    if token.endswith("es") and len(token) > 4:
        out.add(token[:-2])
    if token.endswith("s") and len(token) > 3 and not token.endswith("ss"):
        out.add(token[:-1])
    return out


def absent_terms(terms: Iterable[str], evidence: Iterable[str]) -> list[str]:
    """Those of ``terms`` with no trace in the evidence (every part of a multi-word term must be present)."""
    evidence = list(evidence)
    present = set(tokenize(" ".join(evidence)))
    # A code the question writes one way (QK2290) and the document another (QK-2290) is still there.
    present_codes = set().union(*(reference_codes(text) for text in evidence)) if evidence else set()
    missing = []
    for term in terms:
        codes = reference_codes(term)
        if codes and codes <= present_codes:
            continue
        parts = [t for t in tokenize(term) if t not in STOPWORDS]
        if parts and not all(_variants(p) & present for p in parts):
            missing.append(term)
    return missing


def missing_terms(question: str, evidence: Iterable[str]) -> list[str]:
    """Named terms of the question with no trace in the evidence (accounting for documented aliases)."""
    evidence_list = list(evidence)
    missing = absent_terms(named_terms(question), evidence_list)
    if not missing:
        return []
    from app.rag.aliases import extract_alias_declarations, resolve

    decls = [d for text in evidence_list for d in extract_alias_declarations(text)]
    if not decls:
        return missing
    resolved: list[str] = []
    for term in missing:
        res = resolve(term, decls)
        if res.outcome == "alias" and not absent_terms(res.canonicals, evidence_list):
            continue
        resolved.append(term)
    return resolved
