"""Text normalisation and prompt-injection heuristics."""

import functools
import re
import unicodedata
from array import array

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


_MAX_CLUSTER = 32
# A group of characters whose NFKC form is more than this many times longer is kept as it is,
# so the folded line stays at most this many times the length of the original.
MAX_FOLD_GROWTH = 4


@functools.cache
def _joins_previous() -> frozenset[str]:
    """Characters with no combining class that NFKC may still compose with the character before
    them: the second half of a canonical pair, Hangul vowels and finals, and every character whose
    compatibility form starts with a combining mark or with one of those."""
    second: set[str] = {chr(c) for c in range(0x1161, 0x1176)} | {chr(c) for c in range(0x11A8, 0x11C3)}
    for code in range(0x80, 0x110000):
        decomposition = unicodedata.decomposition(chr(code)).split()
        if len(decomposition) == 2 and not decomposition[0].startswith("<"):
            second.add(chr(int(decomposition[1], 16)))
    joins = {ch for ch in second if not unicodedata.combining(ch)}
    for code in range(0x80, 0x110000):
        ch = chr(code)
        if unicodedata.combining(ch):
            continue
        head = unicodedata.normalize("NFKD", ch)[:1]
        if head and (unicodedata.combining(head) or head in second):
            joins.add(ch)
    return frozenset(joins)


@functools.lru_cache(maxsize=4096)
def _fold(cluster: str) -> str:
    folded = unicodedata.normalize("NFKC", cluster)
    return cluster if len(folded) > MAX_FOLD_GROWTH * len(cluster) else folded


def normalised_chars(text: str) -> tuple[str, "array[int]"]:
    """One line of ``text`` folded as :func:`normalise` folds it, and, for each character of the
    result, the index in ``text`` it came from.

    NFKC, invisible and control characters dropped, and every run of spaces or tabs turned into
    one space (kept at the index of its first character), as in :func:`normalise`; only the strip
    of the line ends is left out, so offsets found in the result map back to ``text``. NFKC is
    applied to small groups of characters that go together (a character and the combining marks
    after it, or characters that compose), so the result is the same as folding the whole line at
    once, with two exceptions: a run of more than 32 combining marks is folded in pieces, and a
    group whose NFKC form is more than ``MAX_FOLD_GROWTH`` times longer is kept as it is. Used to
    find the values the PII rules see (they run on normalised text) without changing the text.
    """
    chars: list[str] = []
    origin = array("q")
    last_space = False

    def emit(folded: str, index: int) -> None:
        nonlocal last_space
        for out in _CONTROL.sub("", folded.translate(_INVISIBLE)):
            if _SPACES.fullmatch(out):
                if last_space:
                    continue
                out = " "
                last_space = True
            else:
                last_space = False
            chars.append(out)
            origin.append(index)

    if text.isascii():
        for index, ch in enumerate(text):
            emit(ch, index)
        return "".join(chars), origin
    joins = _joins_previous()
    start = 0
    cluster = ""
    for index, ch in enumerate(text):
        if cluster and len(cluster) < _MAX_CLUSTER and (unicodedata.combining(ch) or ch in joins):
            cluster += ch
            continue
        if cluster:
            emit(_fold(cluster), start)
        start, cluster = index, ch
    if cluster:
        emit(_fold(cluster), start)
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
