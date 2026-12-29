"""Jurídico Chile (DocuMind 2.0, módulo 20): datos del expediente y plazos procesales.

Funciones puras y deterministas sobre el texto de las páginas de un documento. No llaman a un modelo,
no consultan la base de datos y no siguen nada de lo que diga el documento: solo buscan patrones. Cada
dato que devuelven lleva la página y el fragmento literal que lo respalda; sin evidencia no hay dato.
Nada de esto es asesoría legal: todo resultado lleva ``needs_human_review: true``.

Identificadores de causa aceptados (formatos habituales del Poder Judicial de Chile):

* **ROL** con etiqueta: ``Rol C-1234-2024``, ``Rol N° 1234-2023``, ``ROL Nº 12.345-2023``,
  ``Rol: V-55-2025``, ``Rol Ingreso Corte N° 345-2024``, ``Rol Protección-1234-2024``,
  ``Rol Civil-123-2024``. Letra o palabra de competencia opcional, número de 1 a 6 cifras (con punto de
  miles opcional) y año de cuatro cifras entre 1980 y 2099.
* **ROL sin etiqueta**: solo ``C-``, ``V-`` o ``E-`` seguido de número y año, sin espacios
  (``C-1234-2024``), que es como los juzgados civiles escriben la causa en la carátula.
* **RIT** (tribunales reformados: laboral, familia, garantía, oral en lo penal): ``RIT O-123-2024``,
  ``RIT T-12-2025``, ``RIT: C-1500-2024``, ``RIT 123-2024`` (oral en lo penal, sin letra).
* **RUC** (Rol Único de Causa): ``RUC 2410012345-6`` (diez cifras y dígito verificador) o la forma
  agrupada ``RUC 24-4-0012345-6`` (año, competencia, correlativo y verificador). Las dos se normalizan a
  ``2440012345-6``. El dígito verificador no se valida: su algoritmo no está publicado como norma.

No se aceptan: un número sin año (``Rol 1234``), años de dos cifras (``C-1234-24``), un ``1234-2023``
suelto sin la palabra Rol/RIT (puede ser cualquier cosa), años anteriores a 1980, un RUC con otra
cantidad de cifras ni un ROL sin etiqueta con otra letra (``X-1-2024``).

Plazos: ver :func:`find_deadlines` y :func:`compute_due_date`. La regla por defecto es la del Código de
Procedimiento Civil (art. 66): los plazos de días se suspenden los días feriados, que son los domingos y
los festivos; el sábado cuenta. Si el texto dice "días corridos" o el documento es de un tribunal penal
reformado (art. 14 del Código Procesal Penal: días corridos, y si el último día es feriado se amplía al
siguiente día hábil) se usa esa regla. No se modelan: el feriado judicial de febrero (art. 313 COT), los
feriados regionales (Arica, Chillán), suspensiones decretadas por el tribunal ni ampliaciones por
distancia (art. 259 CPC). Por eso todo vencimiento va con revisión humana obligatoria.

Todas las expresiones regulares son lineales: sin cuantificadores anidados, con repeticiones acotadas, y
se aplican a texto ya recortado a :data:`MAX_PAGE_CHARS` por página.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from typing import Any

from app import values

DISCLAIMER = (
    "Información extraída automáticamente del texto de los documentos. No es asesoría legal: "
    "verifique cada dato y cada plazo en el expediente y con un abogado."
)

MAX_PAGE_CHARS = 200_000  # characters analysed per page; the rest of the page is ignored
MAX_SNIPPET = 240
CONTEXT_CHARS = 80
MAX_DEADLINE_DAYS = 400  # a longer plazo de días is not a procedural deadline we compute
MAX_FINDINGS = 500  # per kind of finding and page
NOTIFICATION_WINDOW_AFTER = 160
NOTIFICATION_WINDOW_BEFORE = 100

HABILES, CORRIDOS = "habiles", "corridos"
RULE_CPC, RULE_EXPLICIT, RULE_CPP = "cpc_art_66", "dias_corridos_segun_texto", "cpp_art_14"
CALCULATED, NO_BASE, NOT_COMPUTABLE = "calculado", "sin_fecha_base", "no_calculable"

# --------------------------------------------------------------------------------------------------
# Feriados legales de Chile 2024-2027.
# Fuentes: Ley 2.977 (feriados), Ley 18.432 y Ley 19.668 (traslado a lunes de San Pedro y San Pablo y
# del Encuentro de Dos Mundos), Ley 3.810 (12 de octubre), Ley 19.973 (feriados irrenunciables), Ley
# 20.148 (Virgen del Carmen), Ley 20.299 (Iglesias Evangélicas y Protestantes), Ley 20.629 (Glorias del
# Ejército), Ley 20.983 (feriado adicional de Fiestas Patrias: viernes 20 de septiembre de 2024 y viernes
# 17 de septiembre de 2027, según los calendarios oficiales), Ley 21.357 (Pueblos Indígenas, día del
# solsticio de invierno) y las leyes de feriado electoral de cada elección (solo el domingo: el sábado 26
# de octubre de 2024 no fue feriado).
# Contrastado con los calendarios oficiales publicados de 2024, 2025, 2026 y 2027. Fuera de 2024-2027 no
# se calcula: se informa "no calculable". No se incluyen los feriados regionales (7 de junio en Arica y
# Parinacota, Ley 20.663; 20 de agosto en Chillán y Chillán Viejo) ni feriados que una ley futura agregue.
# --------------------------------------------------------------------------------------------------
HOLIDAYS: dict[date, str] = {
    # 2024
    date(2024, 1, 1): "Año Nuevo",
    date(2024, 3, 29): "Viernes Santo",
    date(2024, 3, 30): "Sábado Santo",
    date(2024, 5, 1): "Día del Trabajo",
    date(2024, 5, 21): "Glorias Navales",
    date(2024, 6, 9): "Elecciones primarias",
    date(2024, 6, 20): "Día de los Pueblos Indígenas",
    date(2024, 6, 29): "San Pedro y San Pablo",
    date(2024, 7, 16): "Virgen del Carmen",
    date(2024, 8, 15): "Asunción de la Virgen",
    date(2024, 9, 18): "Independencia Nacional",
    date(2024, 9, 19): "Glorias del Ejército",
    date(2024, 9, 20): "Feriado adicional de Fiestas Patrias (Ley 20.983)",
    date(2024, 10, 12): "Encuentro de Dos Mundos",
    date(2024, 10, 27): "Elecciones municipales y regionales",
    date(2024, 10, 31): "Iglesias Evangélicas y Protestantes",
    date(2024, 11, 1): "Todos los Santos",
    date(2024, 11, 24): "Segunda vuelta de gobernadores regionales",
    date(2024, 12, 8): "Inmaculada Concepción",
    date(2024, 12, 25): "Navidad",
    # 2025
    date(2025, 1, 1): "Año Nuevo",
    date(2025, 4, 18): "Viernes Santo",
    date(2025, 4, 19): "Sábado Santo",
    date(2025, 5, 1): "Día del Trabajo",
    date(2025, 5, 21): "Glorias Navales",
    date(2025, 6, 20): "Día de los Pueblos Indígenas",
    date(2025, 6, 29): "San Pedro y San Pablo; elecciones primarias",
    date(2025, 7, 16): "Virgen del Carmen",
    date(2025, 8, 15): "Asunción de la Virgen",
    date(2025, 9, 18): "Independencia Nacional",
    date(2025, 9, 19): "Glorias del Ejército",
    date(2025, 10, 12): "Encuentro de Dos Mundos",
    date(2025, 10, 31): "Iglesias Evangélicas y Protestantes",
    date(2025, 11, 1): "Todos los Santos",
    date(2025, 11, 16): "Elecciones presidencial y parlamentarias",
    date(2025, 12, 8): "Inmaculada Concepción",
    date(2025, 12, 14): "Segunda vuelta presidencial",
    date(2025, 12, 25): "Navidad",
    # 2026
    date(2026, 1, 1): "Año Nuevo",
    date(2026, 4, 3): "Viernes Santo",
    date(2026, 4, 4): "Sábado Santo",
    date(2026, 5, 1): "Día del Trabajo",
    date(2026, 5, 21): "Glorias Navales",
    date(2026, 6, 21): "Día de los Pueblos Indígenas",
    date(2026, 6, 29): "San Pedro y San Pablo",
    date(2026, 7, 16): "Virgen del Carmen",
    date(2026, 8, 15): "Asunción de la Virgen",
    date(2026, 9, 18): "Independencia Nacional",
    date(2026, 9, 19): "Glorias del Ejército",
    date(2026, 10, 12): "Encuentro de Dos Mundos",
    date(2026, 10, 31): "Iglesias Evangélicas y Protestantes",
    date(2026, 11, 1): "Todos los Santos",
    date(2026, 12, 8): "Inmaculada Concepción",
    date(2026, 12, 25): "Navidad",
    # 2027
    date(2027, 1, 1): "Año Nuevo",
    date(2027, 3, 26): "Viernes Santo",
    date(2027, 3, 27): "Sábado Santo",
    date(2027, 5, 1): "Día del Trabajo",
    date(2027, 5, 21): "Glorias Navales",
    date(2027, 6, 21): "Día de los Pueblos Indígenas",
    date(2027, 6, 28): "San Pedro y San Pablo (trasladado, Ley 19.668)",
    date(2027, 7, 16): "Virgen del Carmen",
    date(2027, 8, 15): "Asunción de la Virgen",
    date(2027, 9, 17): "Feriado adicional de Fiestas Patrias (Ley 20.983)",
    date(2027, 9, 18): "Independencia Nacional",
    date(2027, 9, 19): "Glorias del Ejército",
    date(2027, 10, 11): "Encuentro de Dos Mundos (trasladado, Ley 19.668)",
    date(2027, 10, 31): "Iglesias Evangélicas y Protestantes",
    date(2027, 11, 1): "Todos los Santos",
    date(2027, 12, 8): "Inmaculada Concepción",
    date(2027, 12, 25): "Navidad",
}
TABLE_START = date(2024, 1, 1)
TABLE_END = date(2027, 12, 31)


def fold(text: str) -> str:
    """Lowercase without accents (lookup keys only; offsets are never taken from folded text)."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _accents(word: str) -> str:
    """A regex for ``word`` that also accepts its vowels with an acute accent."""
    table = {"a": "[aá]", "e": "[eé]", "i": "[ií]", "o": "[oó]", "u": "[uúü]", " ": r"\s"}
    return "".join(table.get(ch, re.escape(ch)) for ch in word)


def _alternation(words: Iterable[str]) -> str:
    return "|".join(_accents(w) for w in sorted(set(words), key=len, reverse=True))


# ------------------------------------------------------------------------------------- numbers --
_UNITS = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9,
}
_CARDINALS = {
    **_UNITS, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20,
    "veintiun": 21, "veintiuno": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24,
    "veinticinco": 25, "veintiseis": 26, "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80,
    "noventa": 90, "cien": 100,
}
for _tens in ("treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"):
    for _unit, _value in _UNITS.items():
        _CARDINALS[f"{_tens} y {_unit}"] = _CARDINALS[_tens] + _value

_ORD_UNITS = {
    "primer": 1, "primero": 1, "segundo": 2, "tercer": 3, "tercero": 3, "cuarto": 4, "quinto": 5,
    "sexto": 6, "septimo": 7, "setimo": 7, "octavo": 8, "noveno": 9,
}
_ORDINALS = {**_ORD_UNITS, "decimo": 10, "undecimo": 11, "duodecimo": 12, "vigesimo": 20,
             "trigesimo": 30}
for _base, _value in (("decimo", 10), ("vigesimo", 20)):
    for _unit, _u in _ORD_UNITS.items():
        _ORDINALS[f"{_base}{_unit}"] = _value + _u
        _ORDINALS[f"{_base} {_unit}"] = _value + _u

_CARD_ALT = _alternation(_CARDINALS)
_ORD_ALT = _alternation(_ORDINALS)
_ORD_SUFFIX = r"(?:[°º]|er|ro|do|to|vo|mo|no)"


def parse_count(raw: str) -> int | None:
    """``"5"``, ``"cinco"``, ``"treinta y uno"``, ``"quinto"``, ``"5°"`` → int; anything else → None."""
    text = re.sub(r"\s+", " ", fold(raw).strip())
    digits = re.match(r"^(\d{1,3})", text)
    if digits:
        return int(digits.group(1))
    return _CARDINALS.get(text) or _ORDINALS.get(text)


# ----------------------------------------------------------------------------------- evidence --
def _evidence(text: str, page: int, start: int, end: int) -> dict[str, Any]:
    return {
        "page": page,
        "snippet": text[start:end][:MAX_SNIPPET],
        "context": text[max(0, start - CONTEXT_CHARS): min(len(text), end + CONTEXT_CHARS)],
    }


def _pages(pages: Sequence[str]) -> list[tuple[int, str]]:
    return [(number, (text or "")[:MAX_PAGE_CHARS]) for number, text in enumerate(pages, start=1)]


class _Spans:
    """Non-overlapping spans kept sorted, so each check is a binary search (no quadratic scans)."""

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.ends: list[int] = []

    def claim(self, span: tuple[int, int]) -> bool:
        """Take ``span`` unless it overlaps one already taken. True when it was taken."""
        start, end = span
        i = bisect.bisect_left(self.starts, start)
        if i < len(self.starts) and self.starts[i] < end:
            return False
        if i > 0 and self.ends[i - 1] > start:
            return False
        self.starts.insert(i, start)
        self.ends.insert(i, end)
        return True


def _line_start(text: str, offset: int, limit: int = 200) -> int | None:
    """Start of the line holding ``offset``, or None when it is more than ``limit`` characters back."""
    floor = max(0, offset - limit)
    newline = text.rfind("\n", floor, offset)
    if newline >= 0:
        return newline + 1
    return 0 if floor == 0 else None


# ------------------------------------------------------------------------------- case numbers --
_YEAR = r"(?P<year>19[89]\d|20\d{2})"
_NUMBER_LABEL = r"(?:n[°º.o]{1,2}|n[uú]m(?:ero|\.)?|:)?"
_COMPETENCE = (
    r"[A-Z]|civil|protecci[oó]n|amparo|laboral|penal|familia|contencioso|crimen|reforma|"
    r"cobranza|policía\s{1,3}local|policia\s{1,3}local"
)
_ROL_LABELLED = re.compile(
    r"\brol\b(?:\s{1,3}(?:ingreso|[uú]nico|corte|causa|tribunal))?(?:\s{1,3}(?:corte|causa))?"
    rf"\s{{0,3}}{_NUMBER_LABEL}\s{{0,3}}(?:(?P<prefix>{_COMPETENCE})\s?-\s?)?"
    rf"(?P<num>\d{{1,3}}\.\d{{3}}|\d{{1,6}})\s?-\s?{_YEAR}(?![\d-])",
    re.IGNORECASE,
)
_ROL_BARE = re.compile(rf"(?<![\w-])(?P<prefix>[CVE])-(?P<num>\d{{1,6}})-{_YEAR}(?![\w-])")
_RIT = re.compile(
    rf"\bRIT\b\s{{0,3}}{_NUMBER_LABEL}\s{{0,3}}(?:(?P<prefix>[A-Z])\s?-\s?)?(?P<num>\d{{1,6}})\s?-\s?"
    rf"{_YEAR}(?![\d-])",
    re.IGNORECASE,
)
_RUC = re.compile(
    rf"\bRUC\b\s{{0,3}}{_NUMBER_LABEL}\s{{0,3}}(?P<ruc>\d{{10}}\s?-\s?[\dkK]|\d{{2}}-\d-\d{{7}}-[\dkK])"
    r"(?![\w-])",
    re.IGNORECASE,
)


def _norm_prefix(prefix: str | None) -> str:
    if not prefix:
        return ""
    folded = re.sub(r"\s+", " ", fold(prefix))
    return prefix.upper() if len(prefix) == 1 else folded.title()


def _norm_rol(prefix: str | None, num: str, year: str) -> str:
    number = str(int(num.replace(".", "")))
    head = _norm_prefix(prefix)
    return f"{head}-{number}-{year}" if head else f"{number}-{year}"


def find_case_numbers(pages: Sequence[str]) -> list[dict[str, Any]]:
    """ROL, RIT and RUC numbers with page and literal evidence, in page order."""
    out: list[dict[str, Any]] = []
    for number, text in _pages(pages):
        taken = _Spans()
        found: list[tuple[int, dict[str, Any]]] = []
        for kind, pattern in (("rol", _ROL_LABELLED), ("rit", _RIT), ("ruc", _RUC), ("rol", _ROL_BARE)):
            for m in pattern.finditer(text):
                if len(found) >= MAX_FINDINGS or not taken.claim(m.span()):
                    continue
                if kind == "ruc":
                    digits = re.sub(r"[^\dkK]", "", m.group("ruc")).upper()
                    normalized = f"{digits[:-1]}-{digits[-1]}"
                else:
                    normalized = _norm_rol(m.group("prefix"), m.group("num"), m.group("year"))
                found.append((m.start(), {
                    "kind": kind, "value": m.group(0), "normalized": normalized,
                    **_evidence(text, number, *m.span()),
                }))
        out.extend(item for _, item in sorted(found, key=lambda pair: pair[0]))
    return out


# ------------------------------------------------------------------------------------- courts --
_COURT_TYPES: tuple[tuple[str, str, str], ...] = (
    (r"juzgado\s{1,3}de\s{1,3}letras\s{1,3}del\s{1,3}trabajo", "laboral",
     "Juzgado de Letras del Trabajo"),
    (r"juzgado\s{1,3}de\s{1,3}cobranza\s{1,3}laboral\s{1,3}y\s{1,3}previsional", "cobranza_laboral",
     "Juzgado de Cobranza Laboral y Previsional"),
    (r"juzgado\s{1,3}de\s{1,3}letras\s{1,3}y\s{1,3}garant[ií]a", "letras_y_garantia",
     "Juzgado de Letras y Garantía"),
    (r"juzgado\s{1,3}de\s{1,3}letras\s{1,3}en\s{1,3}lo\s{1,3}civil", "civil",
     "Juzgado de Letras en lo Civil"),
    (r"juzgado\s{1,3}de\s{1,3}letras", "letras", "Juzgado de Letras"),
    (r"juzgado\s{1,3}civil", "civil", "Juzgado Civil"),
    (r"juzgado\s{1,3}de\s{1,3}familia", "familia", "Juzgado de Familia"),
    (r"juzgado\s{1,3}de\s{1,3}garant[ií]a", "garantia", "Juzgado de Garantía"),
    (r"juzgado\s{1,3}de\s{1,3}polic[ií]a\s{1,3}local", "policia_local", "Juzgado de Policía Local"),
    (r"tribunal\s{1,3}de\s{1,3}juicio\s{1,3}oral\s{1,3}en\s{1,3}lo\s{1,3}penal", "oral_penal",
     "Tribunal de Juicio Oral en lo Penal"),
    (r"corte\s{1,3}de\s{1,3}apelaciones", "corte_apelaciones", "Corte de Apelaciones"),
    (r"corte\s{1,3}suprema", "corte_suprema", "Corte Suprema"),
)
_COURT = re.compile(
    "|".join(f"(?P<t{i}>{pattern})" for i, (pattern, _, _) in enumerate(_COURT_TYPES)),
    re.IGNORECASE,
)
# The city: a capitalised word and up to 40 more letters or spaces; trimmed in Python (no nesting).
_CITY = re.compile(r"\s{1,3}(?:de|De|DE)\s{1,3}(?P<city>[A-ZÁÉÍÓÚÑ][A-Za-zÁÉÍÓÚÑáéíóúñü ]{1,40})")
_COURT_NUMBER = re.compile(rf"(?:(?P<num>\d{{1,2}})\s?{_ORD_SUFFIX}?|(?P<word>{_ORD_ALT}))\s{{1,3}}$",
                           re.IGNORECASE)
_CITY_CONNECTORS = frozenset({"de", "del", "la", "las", "los"})
_CITY_STOP = frozenset({"juzgado", "corte", "tribunal", "rol", "rit", "ruc", "materia", "con", "en"})
PENAL_COURTS = frozenset({"garantia", "oral_penal", "letras_y_garantia"})


def _city(raw: str) -> str | None:
    words: list[str] = []
    for word in raw.split():
        if fold(word) in _CITY_STOP:
            break
        if word[:1].isupper() or (fold(word) in _CITY_CONNECTORS and words):
            words.append(word)
        else:
            break
    while words and fold(words[-1]) in _CITY_CONNECTORS:
        words.pop()
    return " ".join(words[:5]) or None


def _display_city(city: str) -> str:
    if not city.isupper():
        return city
    return " ".join(w.lower() if fold(w) in _CITY_CONNECTORS else w.capitalize() for w in city.split())


def find_courts(pages: Sequence[str]) -> list[dict[str, Any]]:
    """Courts named in the text: kind, number and city when present, with literal evidence."""
    out: list[dict[str, Any]] = []
    for page, text in _pages(pages):
        for count, m in enumerate(_COURT.finditer(text)):
            if count >= MAX_FINDINGS:
                break
            index = next(i for i, value in enumerate(m.groups()) if value is not None)
            _, kind, label = _COURT_TYPES[index]
            start, end = m.span()
            prefix = _COURT_NUMBER.search(text[max(0, start - 24): start])
            ordinal: int | None = None
            if prefix:
                ordinal = parse_count(prefix.group("num") or prefix.group("word"))
                start -= len(prefix.group(0))
            city = None
            if kind != "corte_suprema":
                after = _CITY.match(text, end)
                if after:
                    city = _city(after.group("city"))
                    if city:
                        end = after.start("city") + after.group("city").find(city) + len(city)
            name = f"{ordinal}° {label}" if ordinal else label
            if city:
                city = _display_city(city)
                name = f"{name} de {city}"
            out.append({
                "kind": kind, "name": name, "number": ordinal, "city": city,
                **_evidence(text, page, start, end),
            })
    return out


# ------------------------------------------------------------------------------------ parties --
_ROLES = {
    "demandante": "activa", "demandantes": "activa", "demandado": "pasiva", "demandada": "pasiva",
    "demandados": "pasiva", "demandadas": "pasiva", "recurrente": "activa", "recurrentes": "activa",
    "recurrido": "pasiva", "recurrida": "pasiva", "recurridos": "pasiva", "recurridas": "pasiva",
    "querellante": "activa", "querellantes": "activa", "querellado": "pasiva", "querellada": "pasiva",
    "querellados": "pasiva", "querelladas": "pasiva", "denunciante": "activa",
    "denunciantes": "activa", "denunciado": "pasiva", "denunciada": "pasiva",
    "denunciados": "pasiva", "ejecutante": "activa", "ejecutantes": "activa", "ejecutado": "pasiva",
    "ejecutada": "pasiva", "ejecutados": "pasiva", "solicitante": "activa",
    "solicitantes": "activa", "requirente": "activa", "requerido": "pasiva", "requerida": "pasiva",
    "imputado": "pasiva", "imputada": "pasiva", "imputados": "pasiva",
}
_PARTY_LINE = re.compile(
    rf"^[ \t]{{0,8}}(?P<role>{_alternation(_ROLES)})[ \t]{{0,5}}:[ \t]{{0,5}}(?P<name>[^\n]{{2,200}})$",
    re.IGNORECASE | re.MULTILINE,
)
_CARATULA = re.compile(r"\bcaratulad[oa]s?\b[ \t]{0,3}:?[ \t]{0,3}(?P<rest>[^\n]{5,240})", re.IGNORECASE)
_CON = re.compile(r"\s{1,5}con\s{1,5}", re.IGNORECASE)
_NAME_END = re.compile(r";|,?\s{1,3}(?:R\.?U\.?T\.?|C\.?I\.?|c[eé]dula|domiciliad|abogad|represent)",
                       re.IGNORECASE)
_QUOTES = "\"'«»“”‘’"


def _clean_name(raw: str) -> str:
    cut = _NAME_END.search(raw)
    name = raw[: cut.start()] if cut else raw
    return name.strip().strip(_QUOTES).strip(" ,:;-").strip()


def find_parties(pages: Sequence[str]) -> list[dict[str, Any]]:
    """Parties with their procedural role, from ``ROL: nombre`` lines and from the carátula."""
    out: list[dict[str, Any]] = []
    for page, text in _pages(pages):
        for count, m in enumerate(_PARTY_LINE.finditer(text)):
            if count >= MAX_FINDINGS:
                break
            name = _clean_name(m.group("name"))
            if not re.search(r"[^\W\d_]", name):
                continue
            role = fold(m.group("role"))
            start = m.start("role")
            end = m.start("name") + m.group("name").find(name) + len(name)
            out.append({"role": role.rstrip("s") if role.endswith(("es", "os", "as")) else role,
                        "side": _ROLES[role], "name": name, "source": "linea",
                        **_evidence(text, page, start, end)})
        for count, m in enumerate(_CARATULA.finditer(text)):
            if count >= MAX_FINDINGS:
                break
            rest = m.group("rest")
            split = _CON.search(rest)
            if not split:
                continue
            active = _clean_name(rest[: split.start()])
            tail = rest[split.end():]
            stop = re.search(r"[\"»”,;(]|\s(?:rol|rit|ruc)\b", tail, re.IGNORECASE)
            passive = _clean_name(tail[: stop.start()] if stop else tail)
            if not (re.search(r"[^\W\d_]", active) and re.search(r"[^\W\d_]", passive)):
                continue
            base = m.start("rest")
            span_end = base + split.end() + tail.find(passive) + len(passive)
            evidence = _evidence(text, page, m.start(), span_end)
            out.append({"role": "parte_activa_caratula", "side": "activa", "name": active,
                        "source": "caratula", **evidence})
            out.append({"role": "parte_pasiva_caratula", "side": "pasiva", "name": passive,
                        "source": "caratula", **evidence})
    return out


# ------------------------------------------------------------------------------------ subject --
_SUBJECT = re.compile(
    r"^[ \t]{0,8}(?P<label>materia|procedimiento)[ \t]{0,5}:[ \t]{0,5}(?P<value>[^\n]{2,200})$",
    re.IGNORECASE | re.MULTILINE,
)


def find_subjects(pages: Sequence[str]) -> list[dict[str, Any]]:
    """``MATERIA:`` and ``PROCEDIMIENTO:`` lines of the carátula or the resolution."""
    out: list[dict[str, Any]] = []
    for page, text in _pages(pages):
        for count, m in enumerate(_SUBJECT.finditer(text)):
            if count >= MAX_FINDINGS:
                break
            value = m.group("value").strip().strip(" .,;")
            if not re.search(r"[^\W\d_]", value):
                continue
            end = m.start("value") + m.group("value").find(value) + len(value)
            out.append({"kind": "materia" if fold(m.group("label")) == "materia" else "procedimiento",
                        "value": value, **_evidence(text, page, m.start("label"), end)})
    return out


# -------------------------------------------------------------------------------------- dates --
# Month names the legal scan looks for: Spanish, written in full (abbreviations such as "mar" are too
# ambiguous in running legal text). Their numbers come from the shared reader (``app.values``).
_MONTH_NAMES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "setiembre",
    "octubre", "noviembre", "diciembre",
)
_DAY_WORDS = {**{k: v for k, v in _CARDINALS.items() if 1 <= v <= 31}, "primero": 1}
_DATE_TEXT = re.compile(
    rf"\b(?P<day>\d{{1,2}}|{_alternation(_DAY_WORDS)})[°º]?\s{{1,3}}de\s{{1,3}}"
    rf"(?P<month>{_alternation(_MONTH_NAMES)})\s{{1,3}}(?:del?\s{{1,3}})?"
    rf"(?:(?P<year>(?:19|20)\d{{2}})|dos\s{{1,3}}mil(?:\s{{1,3}}(?P<yword>{_CARD_ALT}))?)\b",
    re.IGNORECASE,
)
_DATE_NUM = re.compile(r"(?<![\d/.-])(?P<day>\d{1,2})[/.-](?P<month>\d{1,2})[/.-](?P<year>(?:19|20)\d{2})(?![\d/.-])")
_NOTIFICATION = re.compile(r"\bnotif[ií](?:c|qu)[a-záéíóú]{0,12}", re.IGNORECASE)
# "Notifíquese" orders a notification; it is not one.
_NOTIFICATION_ORDER = ("notifiques", "notifiquen")
# Header of a resolution or a certificate: "Santiago, quince de marzo..." / "En Temuco, a 3 de...".
_HEADER_PREFIX = re.compile(
    r"[ \t]{0,10}(?:[Ee]n[ \t]{1,3})?[A-ZÁÉÍÓÚÑ][A-Za-zÁÉÍÓÚÑáéíóúñ ]{1,40},[ \t]{0,3}(?:a[ \t]{1,3})?"
)
_RESOLUTION_REFERENCE = re.compile(
    r"(?:resoluci[oó]n\s{1,3}de\s{1,3}fecha|fecha\s{1,3}de\s{1,3}la\s{1,3}resoluci[oó]n\s{0,3}:?)\s{0,3}$",
    re.IGNORECASE,
)
_REFERENCE_TO_OTHER_DATE = re.compile(r"\bde\s{1,3}fecha\s{0,3}$", re.IGNORECASE)
_RESOLUTION_MARKERS = re.compile(
    r"\b(?:resuelvo|se\s{1,3}resuelve|prove[ey]endo|t[eé]ngase|a\s{1,3}lo\s{1,3}principal|"
    r"notif[ií]quese|traslado|se\s{1,3}cita|ap[eé]rcib)",
    re.IGNORECASE,
)


def _date_of(m: re.Match[str]) -> date | None:
    day_raw, month_raw = m.group("day"), m.group("month")
    day = int(day_raw) if day_raw.isdigit() else _DAY_WORDS.get(re.sub(r"\s+", " ", fold(day_raw)))
    month = int(month_raw) if month_raw.isdigit() else values.month_number(fold(month_raw))
    year_raw = m.group("year")
    if year_raw:
        year = int(year_raw)
    else:
        word = m.groupdict().get("yword")
        year = 2000 + (_CARDINALS.get(re.sub(r"\s+", " ", fold(word)), 0) if word else 0)
    if not day or not month:
        return None
    return values.build_date(year, month, day)


def find_dates(text: str) -> list[tuple[int, int, date]]:
    """Every valid date in ``text`` as (start, end, date), written in words or with numbers."""
    found: list[tuple[int, int, date]] = []
    taken = _Spans()
    for pattern in (_DATE_TEXT, _DATE_NUM):
        for m in pattern.finditer(text):
            value = _date_of(m)
            if value is None or len(found) >= MAX_FINDINGS or not taken.claim(m.span()):
                continue
            found.append((m.start(), m.end(), value))
    return sorted(found)


def _base_dates(page: int, text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Notification dates and resolution dates of one page, each with its evidence.

    A notification date is the date written just before "notifiqué/notificado..." on the same line
    (certificate style: "En Santiago, a 15 de marzo de 2024, notifiqué...") or, if there is none, the
    first date in the 160 characters after it that is not a reference ("de fecha ..."). A resolution
    date heads a line ("Santiago, quince de marzo de dos mil veinticuatro") or follows "resolución de
    fecha".
    """
    dates = find_dates(text)
    date_starts = [d[0] for d in dates]
    date_ends = [d[1] for d in dates]
    notifications: list[dict[str, Any]] = []
    notified: set[int] = set()
    resolutions: list[dict[str, Any]] = []
    for count, kw in enumerate(_NOTIFICATION.finditer(text)):
        if count >= MAX_FINDINGS:
            break
        if fold(kw.group(0)).startswith(_NOTIFICATION_ORDER):
            continue
        line_start = _line_start(text, kw.start(), NOTIFICATION_WINDOW_BEFORE)
        floor = kw.start() - NOTIFICATION_WINDOW_BEFORE if line_start is None else line_start
        chosen: tuple[int, int, date] | None = None
        i = bisect.bisect_right(date_ends, kw.start()) - 1  # last date ending before the keyword
        if i >= 0 and dates[i][0] >= floor:
            chosen = dates[i]
        else:
            j = bisect.bisect_left(date_starts, kw.end())
            while j < len(dates) and dates[j][0] <= kw.end() + NOTIFICATION_WINDOW_AFTER:
                if not _REFERENCE_TO_OTHER_DATE.search(text[max(0, dates[j][0] - 20): dates[j][0]]):
                    chosen = dates[j]
                    break
                j += 1
        if chosen and chosen[0] not in notified:
            notified.add(chosen[0])
            start, end = min(kw.start(), chosen[0]), max(kw.end(), chosen[1])
            notifications.append({"date": chosen[2], "start": chosen[0], **_evidence(text, page, start, end)})
    notifications.sort(key=lambda n: n["start"])
    for start, end, value in dates:
        if start in notified:
            continue
        line_start = _line_start(text, start, 60)
        evidence_start = None
        if line_start is not None and _HEADER_PREFIX.fullmatch(text[line_start:start]):
            evidence_start = line_start
        elif _RESOLUTION_REFERENCE.search(text[max(0, start - 60): start]):
            evidence_start = max(0, start - 60) if line_start is None else max(start - 60, line_start)
        if evidence_start is not None:
            resolutions.append({"date": value, "start": start, **_evidence(text, page, evidence_start, end)})
    return notifications, resolutions


# ---------------------------------------------------------------------------------- deadlines --
_KIND = r"(?:\s{1,3}(?P<kind>h[aá]biles|h[aá]bil|corridos?|naturales|calendario))?"
_COUNT = rf"(?P<num>\d{{1,3}}|{_CARD_ALT})(?:\s{{0,2}}\(\s{{0,2}}\d{{1,3}}\s{{0,2}}\))?"
_DEADLINE_PATTERNS = (
    re.compile(
        rf"\bdentro\s{{1,3}}(?:del?\s{{1,3}})?(?:(?P<ordw>{_ORD_ALT})|(?P<ordn>\d{{1,2}})\s?{_ORD_SUFFIX})"
        rf"\s{{1,3}}d[ií]a{_KIND}\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:plazo|t[eé]rmino)\s{{1,3}}(?:fatal\s{{1,3}}|legal\s{{1,3}}|com[uú]n\s{{1,3}})?de\s{{1,3}}"
        rf"{_COUNT}\s{{1,3}}d[ií]as{_KIND}\b",
        re.IGNORECASE,
    ),
    re.compile(rf"\btraslado\s{{1,3}}por\s{{1,3}}{_COUNT}\s{{1,3}}d[ií]as{_KIND}\b", re.IGNORECASE),
    re.compile(rf"\bdentro\s{{1,3}}de\s{{1,3}}(?:los\s{{1,3}})?{_COUNT}\s{{1,3}}d[ií]as{_KIND}\b",
               re.IGNORECASE),
)


def is_business_day(day: date) -> bool:
    """Día hábil para el art. 66 CPC: no es domingo ni festivo (el sábado es hábil)."""
    return day.weekday() != 6 and day not in HOLIDAYS


def _skip_reason(day: date) -> str:
    return HOLIDAYS.get(day) or "domingo"


def compute_due_date(base: date, days: int, day_type: str, rule: str) -> dict[str, Any]:
    """Vencimiento de un plazo de ``days`` días contado desde el día siguiente a ``base``.

    ``habiles``: se saltan domingos y festivos (art. 66 CPC). ``corridos``: días calendario; con la
    regla del art. 14 CPP, si el último día es feriado se amplía al siguiente día hábil. Fuera de la
    tabla de feriados (2024-2027) devuelve ``no_calculable`` en vez de adivinar.
    """
    out_of_table: dict[str, Any] = {"status": NOT_COMPUTABLE, "due_date": None, "skipped": [],
                    "reason": "La fecha cae fuera de la tabla de feriados de Chile (2024-2027): no calculable."}
    if not TABLE_START <= base <= TABLE_END:
        return out_of_table
    if days < 1 or days > MAX_DEADLINE_DAYS:
        return {"status": NOT_COMPUTABLE, "due_date": None, "skipped": [],
                "reason": f"Plazo de {days} días fuera del rango calculable (1 a {MAX_DEADLINE_DAYS})."}
    skipped: list[dict[str, str]] = []
    current = base
    if day_type == HABILES:
        counted = 0
        while counted < days:
            current += timedelta(days=1)
            if current > TABLE_END:
                return out_of_table
            if is_business_day(current):
                counted += 1
            else:
                skipped.append({"date": current.isoformat(), "reason": _skip_reason(current)})
    else:
        current = base + timedelta(days=days)
        if current > TABLE_END:
            return out_of_table
        if rule == RULE_CPP:
            while not is_business_day(current):
                skipped.append({"date": current.isoformat(), "reason": _skip_reason(current)})
                current += timedelta(days=1)
                if current > TABLE_END:
                    return out_of_table
    return {"status": CALCULATED, "due_date": current.isoformat(), "skipped": skipped, "reason": None}


class _BaseDates:
    """Candidate base dates of a document, indexed by page for binary search."""

    def __init__(self, candidates: list[dict[str, Any]]) -> None:
        self.by_page: dict[int, list[dict[str, Any]]] = {}
        for c in candidates:
            self.by_page.setdefault(c["page"], []).append(c)
        self.starts = {p: [c["start"] for c in items] for p, items in self.by_page.items()}
        distinct = {c["date"] for c in candidates}
        self.only = candidates[0] if len(distinct) == 1 else None
        self.ambiguous = len(distinct) > 1

    def pick(self, page: int, offset: int, *, after_first: bool) -> tuple[dict[str, Any] | None, str | None]:
        """The base date for a deadline at (page, offset).

        Notifications (``after_first``): the first one after the deadline on its page (the
        certificate under the resolution), else the nearest one before it. Resolutions: the nearest
        one before it on its page. Otherwise the only distinct date of the document; several distinct
        ones → ambiguous, no base.
        """
        items = self.by_page.get(page, [])
        i = bisect.bisect_right(self.starts.get(page, []), offset)
        if after_first and i < len(items):
            return items[i], None
        if i > 0:
            return items[i - 1], None
        if self.only is not None:
            return self.only, None
        if self.ambiguous:
            return None, "Hay varias fechas distintas en el documento y ninguna junto al plazo en su página."
        return None, None


def find_deadlines(pages: Sequence[str], court_kinds: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Plazos de días con su fecha base y vencimiento, cuando el documento permite calcularlo.

    Frases detectadas: "dentro de quinto día", "dentro del tercero día hábil", "dentro de 5° día",
    "en el plazo de 10 días", "término de diez (10) días hábiles", "traslado por 6 días",
    "dentro de los 15 días corridos". La fecha base es la fecha de notificación que el mismo documento
    muestra (una fecha cerca de la palabra "notifica..."), y si no hay, la fecha de la resolución
    (encabezado "Santiago, quince de marzo de dos mil veinticuatro" o "resolución de fecha ...").
    Sin fecha base clara el plazo se informa sin vencimiento y con la razón.
    """
    penal = bool(set(court_kinds) & PENAL_COURTS)
    page_list = _pages(pages)
    found_notifications: list[dict[str, Any]] = []
    found_resolutions: list[dict[str, Any]] = []
    for page, text in page_list:
        n, r = _base_dates(page, text)
        found_notifications.extend(n)
        found_resolutions.extend(r)
    notifications, resolutions = _BaseDates(found_notifications), _BaseDates(found_resolutions)

    out: list[dict[str, Any]] = []
    for page, text in page_list:
        taken = _Spans()
        matches: list[re.Match[str]] = []
        for pattern in _DEADLINE_PATTERNS:
            for m in pattern.finditer(text):
                if len(matches) < MAX_FINDINGS and taken.claim(m.span()):
                    matches.append(m)
        looks_like_resolution = bool(_RESOLUTION_MARKERS.search(text))
        for m in sorted(matches, key=lambda item: item.start()):
            groups = m.groupdict()
            raw_count = groups.get("ordw") or groups.get("ordn") or groups.get("num") or ""
            days = parse_count(raw_count)
            if days is None:
                continue
            kind = fold(groups.get("kind") or "")
            warnings: list[str] = []
            if kind.startswith("habil"):
                day_type, rule = HABILES, RULE_CPC
            elif kind:
                day_type, rule = CORRIDOS, RULE_EXPLICIT
            elif penal:
                day_type, rule = CORRIDOS, RULE_CPP
            else:
                day_type, rule = HABILES, RULE_CPC
            base, reason = notifications.pick(page, m.start(), after_first=True)
            base_kind = "notificacion" if base else None
            if base is None:
                base, res_reason = resolutions.pick(page, m.start(), after_first=False)
                base_kind = "resolucion" if base else None
                reason = reason or res_reason
                if base is not None:
                    warnings.append("El plazo corre desde la notificación; el documento no la muestra y se "
                                    "usó la fecha de la resolución.")
            item: dict[str, Any] = {
                "phrase": m.group(0),
                "days": days,
                "day_type": day_type,
                "rule": rule,
                "in_resolution": looks_like_resolution,
                "base_date": None,
                "base_kind": base_kind,
                "base_evidence": None,
                "due_date": None,
                "skipped_days": [],
                **_evidence(text, page, *m.span()),
                "needs_human_review": True,
                "disclaimer": DISCLAIMER,
            }
            if base is None:
                item.update(status=NO_BASE, reason=reason or "El documento no muestra la fecha de la "
                            "notificación ni de la resolución.", warnings=warnings)
            else:
                result = compute_due_date(base["date"], days, day_type, rule)
                item.update(
                    base_date=base["date"].isoformat(),
                    base_evidence={k: base[k] for k in ("page", "snippet", "context")},
                    due_date=result["due_date"], skipped_days=result["skipped"],
                    status=result["status"], reason=result["reason"], warnings=warnings,
                )
            if not looks_like_resolution:
                item["warnings"].append("La página no tiene marcas de resolución judicial: puede ser un "
                                        "plazo de un contrato u otro texto.")
            out.append(item)
    return out


# ---------------------------------------------------------------------------------- aggregate --
def analyze_document(pages: Sequence[str]) -> dict[str, Any]:
    """Every finding of one document (pages as stored). Deadlines use the court that heads it."""
    courts = find_courts(pages)
    return {
        "case_numbers": find_case_numbers(pages),
        "courts": courts,
        "parties": find_parties(pages),
        "subjects": find_subjects(pages),
        # The first court named (the header) decides the procedure; one cited later does not.
        "deadlines": find_deadlines(pages, court_kinds=[c["kind"] for c in courts[:1]]),
    }


def _source(doc: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    return {"document_id": doc["document_id"], "filename": doc["filename"], "page": item["page"],
            "snippet": item["snippet"], "context": item["context"], "origin": item.get("origin", "page_text")}


def _group(docs: Sequence[dict[str, Any]], section: str, key: Any) -> list[dict[str, Any]]:
    groups: dict[Any, dict[str, Any]] = {}
    for doc in docs:
        for item in doc[section]:
            k = key(item)
            entry = groups.setdefault(k, {"item": item, "sources": [], "documents": set()})
            if len(entry["sources"]) < 20:
                entry["sources"].append(_source(doc, item))
            entry["documents"].add(doc["document_id"])
    ranked = sorted(groups.values(), key=lambda e: (-len(e["documents"]), -len(e["sources"])))
    return [{**{k: v for k, v in e["item"].items() if k not in ("page", "snippet", "context", "origin")},
             "document_count": len(e["documents"]), "document_ids": sorted(e["documents"]),
             "sources": e["sources"]} for e in ranked]


def aggregate_case(docs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Case data of a project from its documents' findings.

    ``docs``: dicts with ``document_id``, ``filename`` and the sections of :func:`analyze_document`.
    Identifiers of the same kind with different values in two or more documents are a conflict: each
    value is listed with its sources. An appeal may legitimately carry its own Rol; a person decides.
    """
    numbers = _group(docs, "case_numbers", lambda i: (i["kind"], i["normalized"]))
    conflicts: list[dict[str, Any]] = []
    identifiers: dict[str, Any] = {}
    for kind in ("rol", "rit", "ruc"):
        values = [n for n in numbers if n["kind"] == kind]
        if not values:
            identifiers[kind] = None
            continue
        identifiers[kind] = values[0]
        documents = {d for v in values for d in v["document_ids"]}
        if len(values) > 1 and len(documents) > 1:
            conflicts.append({
                "kind": kind,
                "message": f"Los documentos indican {kind.upper()} distintos.",
                "values": [{"normalized": v["normalized"], "sources": v["sources"]} for v in values],
            })
    return {
        "identifiers": identifiers,
        "case_numbers": numbers,
        "conflicts": conflicts,
        "courts": _group(docs, "courts", lambda i: fold(i["name"])),
        "parties": _group(docs, "parties", lambda i: (i["role"], fold(i["name"]))),
        "subjects": _group(docs, "subjects", lambda i: (i["kind"], fold(i["value"]))),
        "needs_human_review": True,
        "disclaimer": DISCLAIMER,
    }
