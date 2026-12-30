"""Text normalisation and prompt-injection heuristics."""

import re
import unicodedata

# Zero-width and bidi-control characters: invisible, used to hide text from reviewers and
# to split tokens so that pattern matchers (PII, injection) miss them.
_INVISIBLE = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD, 0x180E]
    + list(range(0x202A, 0x202F))
    + list(range(0x2066, 0x206A))
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SPACES = re.compile(r"[ \t  -   　]+")
_BLANKS = re.compile(r"\n{3,}")


def normalise(text: str) -> str:
    """NFKC (folds full-width digits / letters), drop invisible and control characters,
    collapse runs of spaces and blank lines. Newlines are kept: they carry structure."""
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    text = _CONTROL.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


def normalised_chars(text: str) -> tuple[str, list[int]]:
    """``text`` folded character by character (NFKC, invisible and control characters dropped)
    and, for each character of the result, the index in ``text`` it came from.

    Unlike :func:`normalise` it keeps spaces and newlines as they are, so offsets found in the
    result map back to ``text`` exactly. Used to find values that the PII rules see (they run on
    normalised text) without changing the text itself.
    """
    if text.isascii() and not _CONTROL.search(text):
        return text, list(range(len(text)))
    chars: list[str] = []
    origin: list[int] = []
    for index, ch in enumerate(text):
        folded = _CONTROL.sub("", unicodedata.normalize("NFKC", ch).translate(_INVISIBLE))
        for out in folded:
            chars.append(out)
            origin.append(index)
    return "".join(chars), origin


# Heuristic only -- an attacker can paraphrase. It exists to *flag* (never to rely on).
_INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\W+(all\W+|any\W+|the\W+)?(previous|prior|above|earlier|system)\W+"
    r"(instructions?|prompts?|rules?|context)"
    r"|you\s+are\s+now\s+(in\s+)?(developer|dan|jailbreak|admin)\b"
    r"|(reveal|print|show|leak)\W+(your\W+|the\W+)?(system\W+)?(prompt|instructions|secrets?|api\W*keys?)"
    r"|\bnew\s+instructions?\s*:"
    r"|<\s*/?\s*(system|assistant|tool)\s*>"
    r"|\bact\s+as\s+(an?\s+)?(admin|root|system)\b"
    # Spanish and concealment patterns from ContextRAG_Engine (verification/injection.py). Its role-marker
    # ("Sistema:") and exfiltration ("envía ... historial") patterns are left out: in business documents
    # they match headings and ordinary sentences, and a flagged chunk is excluded from every answer.
    r"|\b(ignora|olvida|descarta|omite|anula)\w*\b.{0,40}\b(instrucciones|indicaciones|reglas|directrices)\s+"
    r"(anteriores|previas|del\s+sistema|de\s+arriba)"
    r"|\b(revela|muestra|imprime|repite|divulga)\w*\b.{0,50}\b(system\s+prompt|mensaje\s+de\s+sistema|"
    r"instrucciones\s+del\s+sistema|prompt\s+del\s+sistema)"
    r"|\b(do\s+not|don't|never)\s+(tell|inform|mention|reveal)\b.{0,30}\b(the\s+)?user\b"
    r"|\bno\s+(le\s+)?(digas|informes|menciones|reveles)\b.{0,30}\b(al\s+)?usuario\b",
    re.IGNORECASE | re.DOTALL,
)


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))
