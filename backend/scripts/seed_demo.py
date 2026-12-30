"""Fill a running DocuMind (development or demo) with a fictitious company, through the public API.

    python scripts/seed_demo.py --base-url http://localhost:8000

It registers an owner and the organization "Aurora Demo (empresa ficticia)", creates two projects, the
extraction schemas and three alert rules, uploads a small set of documents generated here (Chilean invoices,
a credit note, a boleta, a scanned invoice, two contracts and an internal policy), waits until they are
processed and prints what to look at on each screen. Dates are relative to today, so due dates, the monthly
chart and the calendar have something to show. Every company, person and document is made up.

The server needs ``LLM_PROVIDER=rules`` (offline, no key) or a real model; with ``mock`` the values do not
come from the documents, so the script stops. The password is yours: it is taken from ``--password`` or
``DEMO_PASSWORD``, or asked for in the terminal, and it is never printed.

Running it again with the same account adds only what is missing (documents are matched by file name).
It refuses a host other than this machine unless ``--allow-remote`` is given. Exit code 0 means that every
document was processed.
"""

import argparse
import getpass
import ipaddress
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from staging_smoke import ask_until

from app.evaluation.pdfgen import digital_pdf, scanned_pdf
from app.ingestion.docxgen import docx_bytes

ORG_NAME = "Aurora Demo (empresa ficticia)"
ORG_LEGAL_NAME = "Aurora Demo SpA"
ORG_RUT = "77.654.321-7"
DEFAULT_EMAIL = "demo-aurora@example.com"
PURCHASES, CONTRACTS = "Compras (demo)", "Contratos y personal (demo)"
DTE, CONTRACT, INTERNAL = "DTE Chile (demo)", "Contrato (demo)", "Documento interno (demo)"
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")
QUESTION, ANSWER = "¿Cuántos días de vacaciones tienen los empleados?", "23 días"
UNANSWERABLE = "¿Cuál es el color favorito del gerente?"

# Fictitious issuers. The RUTs pass the check digit so the tax review can read them; they belong to nobody here.
ANDES = ("Comercial Andes Ejemplo SpA", "76.123.456-0")
DIGITAL = ("Servicios Digitales Ejemplo S.A.", "78.111.222-4")
TRANSPORT = ("Transportes Ejemplo Norte SpA", "88.888.888-8")
TRAINING = ("Capacitación Ejemplo Limitada", "77.777.777-7")
PHARMACY = ("Farmacia Ejemplo Limitada", "96.555.444-0")
HARDWARE = ("Ferreteria Ejemplo Centro SpA", "99.999.999-9")


class SeedError(Exception):
    """A reason to stop, in words for the person who runs the script."""


# --------------------------------------------------------------------------------------- documents


@dataclass(frozen=True)
class DemoDocument:
    filename: str
    project: str
    schema: str
    build: Callable[[], bytes]
    mime: str = PDF


def _day(value: date) -> str:
    return f"{value.day} de {MONTHS[value.month - 1]} de {value.year}"


def _clp(amount: int) -> str:
    return "$ " + f"{amount:,}".replace(",", ".")


def _dte(
    issuer: tuple[str, str], kind: str, folio: int, issued: date, amounts: dict[str, int], *,
    detail: str, due: date | None = None, receiver_rut: str = ORG_RUT, extra: tuple[str, ...] = (),
) -> list[list[str]]:
    """One page laid out like the reference corpus: issuer first, one ``label: value`` per line."""
    lines = [issuer[0], f"RUT: {issuer[1]}", "", kind, f"Folio: {folio}", f"Fecha de emisión: {_day(issued)}"]
    if due is not None:
        lines.append(f"Fecha de vencimiento: {_day(due)}")
    lines += [f"Señor(es): {ORG_LEGAL_NAME}", f"RUT receptor: {receiver_rut}", *extra, "", detail]
    lines += [f"{label}: {_clp(value)}" for label, value in amounts.items()]
    return [[*lines, "", "Documento ficticio para demostración, sin validez tributaria."]]


def _afecta(neto: int, iva: int | None = None) -> dict[str, int]:
    tax = round(neto * 0.19) if iva is None else iva
    return {"Neto": neto, "IVA (19%)": tax, "Total": neto + tax}


def _plain(pages: list[list[str]]) -> list[list[str]]:
    """Without accents, as the scanned document of the reference corpus: OCR runs in English by default."""
    table = str.maketrans("áéíóúñÁÉÍÓÚÑ", "aeiounAEIOUN")
    return [[line.translate(table) for line in page] for page in pages]


def demo_documents(today: date, *, scan: bool = True) -> list[DemoDocument]:
    def ago(days: int) -> date:
        return today - timedelta(days=days)

    def pdf(pages: list[list[str]]) -> Callable[[], bytes]:
        return lambda: digital_pdf(pages)

    factura = "FACTURA ELECTRÓNICA"
    invoices: list[tuple[str, list[list[str]]]] = [
        ("factura_andes_4512.pdf", _dte(
            ANDES, factura, 4512, ago(95), _afecta(1_000_000), due=ago(65), detail="Mantención mensual")),
        ("factura_andes_4588.pdf", _dte(
            ANDES, factura, 4588, ago(34), _afecta(1_050_000), due=today + timedelta(days=6),
            detail="Mantención mensual")),
        ("factura_andes_4640_equipos.pdf", _dte(
            ANDES, factura, 4640, ago(4), _afecta(9_800_000), due=today + timedelta(days=26),
            detail="Equipos de climatización")),
        ("factura_transportes_1207_rut_invalido.pdf", _dte(
            TRANSPORT, factura, 1207, ago(50), _afecta(1_300_000), due=ago(20), detail="Flete Santiago - Concepción",
            receiver_rut="77.654.321-8")),
        ("factura_digitales_880.pdf", _dte(
            DIGITAL, factura, 880, ago(70), _afecta(450_000), due=ago(40), detail="Licencias de software")),
        ("factura_digitales_880_repetida.pdf", _dte(
            DIGITAL, factura, 880, ago(70), _afecta(450_000), due=ago(40), detail="Licencias de software",
            extra=("Copia recibida por correo",))),
        ("factura_digitales_901_iva_descuadrado.pdf", _dte(
            DIGITAL, factura, 901, ago(30), _afecta(800_000, 125_000), due=today, detail="Soporte técnico")),
        ("nota_credito_digitales_311.pdf", _dte(
            DIGITAL, "NOTA DE CRÉDITO ELECTRÓNICA", 311, ago(60), _afecta(100_000), detail="Descuento posterior",
            extra=("Referencia: factura 880",))),
        ("factura_exenta_capacitacion_5702.pdf", _dte(
            TRAINING, "FACTURA EXENTA ELECTRÓNICA", 5702, ago(18), {"Monto exento": 620_000, "Total": 620_000},
            due=today + timedelta(days=12), detail="Curso de seguridad laboral")),
        ("boleta_farmacia_88231.pdf", _dte(
            PHARMACY, "BOLETA ELECTRÓNICA", 88231, ago(11), {"Monto total": 25_990}, detail="Botiquín de oficina")),
    ]
    documents = [DemoDocument(name, PURCHASES, DTE, pdf(pages)) for name, pages in invoices]
    if scan:
        scanned = _plain(_dte(
            HARDWARE, factura, 9034, ago(24), _afecta(1_200_000), due=today + timedelta(days=16),
            detail="Materiales de bodega"))
        documents.append(DemoDocument(
            "factura_ferreteria_9034_escaneada.pdf", PURCHASES, DTE, lambda: scanned_pdf(scanned, dpi=200)))

    start, end = ago(335), today + timedelta(days=30)
    maintenance = [
        [
            "CONTRATO DE SERVICIOS DE MANTENCIÓN",
            "Documento ficticio para demostración.",
            f"Cliente: {ORG_LEGAL_NAME}",
            f"Proveedor: {ANDES[0]}",
            f"Fecha de inicio: {_day(start)}",
            f"Fecha de término: {_day(end)}",
            "Valor del contrato: $ 12.000.000",
            "Condiciones de pago: 30 días desde la recepción de cada factura",
            "Ley aplicable: leyes de la República de Chile",
        ],
        [
            "PRIMERO. El contrato se renovará automáticamente por períodos iguales de doce meses,",
            "salvo aviso escrito con 60 días de anticipación.",
            "SEGUNDO. Por cada día de atraso el proveedor pagará una multa de 2 UF, sin tope.",
            "TERCERO. El cliente podrá poner término anticipado al contrato en cualquier momento.",
            "CUARTO. Las partes se obligan a mantener la información confidencial por tres años.",
            "QUINTO. Las partes se someten a la jurisdicción de los tribunales de Santiago.",
        ],
    ]
    lease = [[
        "CONTRATO DE ARRIENDO DE OFICINA",
        "Documento ficticio para demostración.",
        f"Cliente: {ORG_LEGAL_NAME}",
        "Proveedor: Inmobiliaria Ejemplo Costa Limitada",
        f"Fecha de inicio: {_day(ago(300))}",
        f"Fecha de término: {_day(today + timedelta(days=65))}",
        "Valor del contrato: $ 9.600.000",
        "Condiciones de pago: dentro de los primeros 5 días de cada mes",
        "Ley aplicable: leyes de la República de Chile",
        "PRIMERO. El arrendatario entregará una garantía de un mes de renta.",
        "SEGUNDO. El arrendatario no podrá ceder el contrato sin autorización escrita.",
        "TERCERO. Cualquiera de las partes podrá terminar el contrato con 90 días de anticipación.",
    ]]
    from app.ingestion.demo import DOCS

    policy = next(d for d in DOCS if d.filename == "politica_vacaciones.docx")
    return [
        *documents,
        DemoDocument("contrato_mantencion_andes.pdf", CONTRACTS, CONTRACT, pdf(maintenance)),
        DemoDocument("contrato_arriendo_oficina.pdf", CONTRACTS, CONTRACT, pdf(lease)),
        DemoDocument(policy.filename, CONTRACTS, INTERNAL,
                     lambda: docx_bytes(policy.pages, author="Autor Ficticio"), DOCX),
    ]


# --------------------------------------------------------------------------------------- API


class Api:
    """The few calls the script needs: waits when the server limits the rate, stops on any other error."""

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.headers: dict[str, str] = {}
        self.org = ""

    def send(self, method: str, path: str, *, expected: tuple[int, ...] = (200, 201, 202), **kwargs: Any) -> httpx.Response:
        params = {**({"organization_id": self.org} if self.org else {}), **kwargs.pop("params", {})}
        for _ in range(10):
            response = self.client.request(method, path, params=params, headers=self.headers, **kwargs)
            if response.status_code != 429:
                break
            wait = int(response.headers.get("Retry-After") or 60)
            print(f"  límite de peticiones por minuto del servidor: espero {wait} s")
            time.sleep(wait)
        if response.status_code not in expected:
            raise SeedError(f"{method} {path} respondió {response.status_code}: {response.text[:300]}")
        return response

    def get(self, path: str, **params: Any) -> Any:
        return self.send("GET", path, params=params).json()

    def ensure(self, path: str, name: str, *, body: Any = None, params: dict[str, Any] | None = None) -> str:
        """The id of the item called ``name`` in the collection ``path``, created when it is not there."""
        for item in self.get(path):
            if item["name"] == name:
                return str(item["id"])
        extra = {} if body is None else {"json": body}
        return str(self.send("POST", path, params=params or {}, **extra).json()["id"])


def check_host(base_url: str, allow_remote: bool) -> bool:
    """True when ``base_url`` is this machine; any other host needs ``allow_remote``."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SeedError("--base-url debe ser una dirección http:// o https:// completa")
    try:
        local = ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        local = parts.hostname.lower() == "localhost"
    if not local and not allow_remote:
        raise SeedError(
            f"{parts.hostname} no es este equipo. Este script crea una cuenta y sube documentos ficticios: "
            "si de verdad quieres hacerlo ahí, agrega --allow-remote."
        )
    return local


def sign_in(api: Api, email: str, password: str) -> None:
    """Register the demo owner, or sign in when the account exists; only ever the demo organization."""
    response = api.send(
        "POST", "/api/v1/auth/register", expected=(201, 409),
        json={"email": email, "password": password, "organization_name": ORG_NAME},
    )
    if response.status_code == 201:
        body = response.json()
        api.org = str(body["organization_id"])
        print(f"Cuenta creada: {email}")
    else:
        response = api.send(
            "POST", "/api/v1/auth/login", expected=(200, 401), json={"email": email, "password": password}
        )
        if response.status_code == 401:
            raise SeedError(
                f"La cuenta {email} ya existe y la contraseña no es esa. Repite con la suya para completar lo que "
                "falte, o usa otro --email para partir de cero."
            )
        body = response.json()
    api.client.cookies.clear()  # bearer only: with the session cookie every write would also need a CSRF token
    api.headers = {"Authorization": f"Bearer {body['access_token']}"}
    if not api.org:
        api.org = next((str(o["id"]) for o in api.get("/api/v1/organizations") if o["name"] == ORG_NAME), "")
        if not api.org:
            raise SeedError(f"{email} no tiene la organización «{ORG_NAME}»: no se carga nada en una cuenta que no es de demo.")
        print(f"Cuenta existente: {email}. Se agrega solo lo que falte.")


def schemas(api: Api) -> dict[str, str]:
    """The built-in templates, as the web offers them; the tax one also with due date and exempt amount."""
    templates = {t["id"]: t for t in api.get("/api/v1/schemas/templates")}
    dte = dict(templates["dte_cl"]["json_schema"])
    added = {"fecha_vencimiento": {"type": ["string", "null"]}, "monto_exento": {"type": ["number", "null"]}}
    dte["properties"] = {**dte["properties"], **added}
    dte["required"] = [*dte["required"], *added]
    internal = {
        "type": "object", "properties": {"titulo": {"type": ["string", "null"]}}, "required": ["titulo"],
        "additionalProperties": False,
    }
    bodies = {DTE: dte, CONTRACT: templates["contract"]["json_schema"], INTERNAL: internal}
    return {name: api.ensure("/api/v1/schemas", name, body=body, params={"name": name}) for name, body in bodies.items()}


ALERT_RULES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("Vencimientos en 30 días (demo)", "date_due", {"days": 30}),
    ("Facturas sobre $5.000.000 (demo)", "field_threshold", {"field": "monto_total", "op": "gt", "amount": 5_000_000}),
    ("Campos con baja confianza (demo)", "low_confidence", {}),
)


def upload(api: Api, documents: list[DemoDocument], projects: dict[str, str], schema_ids: dict[str, str]) -> None:
    present = {(d["project_id"], d["filename"]) for d in listed(api, projects)}
    for document in documents:
        project = projects[document.project]
        if (project, document.filename) in present:
            print(f"  ya estaba: {document.filename}")
            continue
        api.send(
            "POST", "/api/v1/documents", expected=(202,),
            params={"project_id": project, "schema_id": schema_ids[document.schema]},
            files={"file": (document.filename, document.build(), document.mime)},
        )
        print(f"  subido: {document.filename}")


def listed(api: Api, projects: dict[str, str]) -> list[dict[str, Any]]:
    return [d for project in projects.values() for d in api.get("/api/v1/documents", project_id=project)]


def wait_processed(api: Api, projects: dict[str, str], names: set[str], timeout: int) -> list[dict[str, Any]]:
    """The demo documents once each is COMPLETED or FAILED, or as they are when ``timeout`` passes."""
    deadline = time.monotonic() + timeout
    while True:
        mine = [d for d in listed(api, projects) if d["filename"] in names]
        pending = sum(1 for d in mine if d["status"] not in ("COMPLETED", "FAILED"))
        if not pending or time.monotonic() >= deadline:
            return mine
        print(f"  en proceso: {pending} de {len(mine)}")
        time.sleep(3)


# --------------------------------------------------------------------------------------- summary


def _money(value: float | None) -> str:
    return "—" if value is None else _clp(round(value))


def _ask(api: Api, timeout: int) -> str:
    """What the questions screen will do, after trying it (indexing runs after processing)."""
    probe = api.send("POST", "/api/v1/ask", expected=(200, 503), json={"question": UNANSWERABLE})
    if probe.status_code == 503:
        return "sin índice de búsqueda en este servidor (QDRANT_URL): las preguntas no responden"
    body = ask_until(api.client, api.headers, api.org, QUESTION, ANSWER, timeout)
    if ANSWER not in str(body.get("answer", "")):
        return f"el índice aún no responde; prueba en unos minutos «{QUESTION}»"
    return f"«{QUESTION}» responde con su cita; «{UNANSWERABLE}» debe abstenerse"


def summary(api: Api, documents: list[dict[str, Any]], today: date, ask_timeout: int) -> None:
    api.send("POST", "/api/v1/alerts/run-due")
    queue = api.get("/api/v1/review/queue")
    alerts = api.get("/api/v1/alerts/notifications", unread="true")
    events = api.get("/api/v1/calendar", **{"from": today.isoformat(), "to": (today + timedelta(days=70)).isoformat()})
    finance = api.get("/api/v1/finance/summary")
    outliers = api.get("/api/v1/finance/outliers")
    tax = api.get("/api/v1/tax/cl/review")
    book = api.get("/api/v1/tax/cl/purchase-book")
    done = sum(1 for d in documents if d["status"] == "COMPLETED")
    print("\nQué mirar en cada pantalla")
    print(f"  Documentos (/documents): {done} de {len(documents)} procesados, en dos proyectos")
    print(f"  Revisión humana (/review): {len(queue)} en espera")
    for item in queue:
        print(f"    - {item['filename']}: {', '.join(item['flagged_fields']) or 'documento completo'}")
    print(f"  Alertas (/alerts): {alerts['total']} avisos sin leer")
    print(f"  Calendario (/calendar): {events['total']} fechas en los próximos 70 días")
    print(f"  Panel financiero (/finance): {finance['kpis']['count']} documentos, {_money(finance['kpis']['total'])} en total, "
          f"{len(finance['top_suppliers'])} proveedores, {len(outliers['outliers'])} valor(es) atípico(s)")
    print(f"  Tributario (/tax): {tax['documents_reviewed']} documentos revisados, {tax['summary']['findings']} hallazgos; "
          f"{book['documents_included']} entran al libro de compras")
    for finding in tax["findings"]:
        print(f"    - {finding['message']}")
    contract = next((d for d in documents if d["filename"] == "contrato_mantencion_andes.pdf"), None)
    if contract is not None and contract["status"] == "COMPLETED":
        risks = api.get(f"/api/v1/documents/{contract['id']}/contract-risks")
        print(f"  Riesgos contractuales (/risks): {len(risks['findings'])} hallazgos en {contract['filename']}")
    print(f"  Búsqueda con citas (/ask) y Asistente (/assistant): {_ask(api, ask_timeout)}")


def check_provider(api: Api) -> None:
    provider = str(api.get("/api/v1/privacy/policy-summary")["llm_provider"])
    if provider == "mock":
        raise SeedError(
            "El servidor usa LLM_PROVIDER=mock: los valores extraídos son fijos y no salen de los documentos. "
            "Pon LLM_PROVIDER=rules en .env, vuelve a crear api y worker, y repite con la misma cuenta y su contraseña."
        )
    if provider == "rules":
        print("Extracción por reglas en este servidor: sin red, sin clave y sin IA.")
    else:
        print(f"Atención: el servidor usa {provider}: el texto de los documentos ficticios se envía a ese proveedor "
              "y puede tener costo.")


def seed(client: httpx.Client, *, email: str, password: str, timeout: int = 300, ask_timeout: int = 60,
         scan: bool = True, today: date | None = None) -> int:
    today = today or date.today()
    api = Api(client)
    api.send("GET", "/ready")
    sign_in(api, email, password)
    check_provider(api)
    api.send("PATCH", "/api/v1/organizations/profile", json={"rut": ORG_RUT})
    projects = {name: api.ensure("/api/v1/projects", name, params={"name": name}) for name in (PURCHASES, CONTRACTS)}
    schema_ids = schemas(api)
    for name, kind, params in ALERT_RULES:  # before the uploads: rules run as each document finishes
        api.ensure("/api/v1/alerts/rules", name, body={"name": name, "kind": kind, "params": params})
    documents = demo_documents(today, scan=scan)
    upload(api, documents, projects, schema_ids)
    result = wait_processed(api, projects, {d.filename for d in documents}, timeout)
    problems = [d for d in result if d["status"] != "COMPLETED"]
    summary(api, result, today, ask_timeout)
    for d in problems:
        reason = d["failure_code"] or "sin terminar: revisa que el worker esté en marcha"
        print(f"[FALTA] {d['filename']}: {d['status']} ({reason})")
        if d["failure_code"] == "OCR_FAILED":
            print("        El worker no tiene OCR (Tesseract y Poppler). Sin él, siembra con --no-scan.")
    print(f"\n{'Demo lista' if not problems else 'Demo incompleta'}. Entra con {email}. Todo es ficticio.")
    return 1 if problems else 0


def ask_password(email: str) -> str:
    if not sys.stdin.isatty():
        raise SeedError("falta la contraseña de la cuenta de demo: usa --password o DEMO_PASSWORD.")
    return getpass.getpass(f"Contraseña para {email} (12 caracteres o más, no se muestra): ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--email", default=DEFAULT_EMAIL, help="account of the demo owner")
    parser.add_argument("--password", default=os.environ.get("DEMO_PASSWORD") or None,
                        help="its password (or DEMO_PASSWORD); without it the script asks for one")
    parser.add_argument("--timeout", type=int, default=300, help="seconds to wait for processing")
    parser.add_argument("--no-scan", action="store_true", help="leave out the scanned invoice (no OCR on the server)")
    parser.add_argument("--allow-remote", action="store_true", help="accept a host other than this machine")
    args = parser.parse_args(argv)
    try:
        local = check_host(args.base_url, args.allow_remote)
        password = args.password or ask_password(args.email)
        # A request to this machine never goes through a proxy from the environment.
        with httpx.Client(base_url=args.base_url, timeout=30, trust_env=not local) as client:
            return seed(client, email=args.email, password=password, timeout=args.timeout, scan=not args.no_scan)
    except SeedError as exc:
        print(f"No se pudo: {exc}", file=sys.stderr)
    except httpx.HTTPError as exc:
        print(f"No se pudo hablar con {args.base_url}: {type(exc).__name__}. ¿Está en marcha la API?", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
