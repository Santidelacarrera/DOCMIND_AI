"""Generate docs/AUTHORIZATION_MATRIX.md from the running application's routes.

Each row is one endpoint with the membership check its handler calls. A row without a check is only acceptable
for endpoints that authenticate in another way (login, registration, invitation tokens) or that are public.

    python scripts/authorization_matrix.py            # writes docs/AUTHORIZATION_MATRIX.md
"""

import inspect
import re
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute

from app import main

OUT = Path(__file__).resolve().parents[2] / "docs" / "AUTHORIZATION_MATRIX.md"
CHECK = re.compile(
    r"(?:membership|require_document|require_project|accessible_project_ids|verify_and_parse_webhook|authenticate_realtime_websocket)\([^)]*\)"
)
NO_CHECK_BY_DESIGN = {
    "/api/v1/public/config",
    "/api/v1/plans",
    "/api/v1/billing/webhooks/{provider}",
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/logout",
    "/api/v1/auth/me",
    "/api/v1/auth/sessions/revoke-all",
    "/api/v1/auth/password-reset/request",
    "/api/v1/auth/password-reset/confirm",
    "/api/v1/auth/change-password",
    "/api/v1/auth/mfa/setup",
    "/api/v1/auth/mfa/enable",
    "/api/v1/auth/mfa/disable",
    "/api/v1/auth/sso/providers",
    "/api/v1/auth/sso/oidc/start",
    "/api/v1/auth/sso/oidc/callback",
    "/api/v1/organizations",
    "/api/v1/invitations/accept",
    "/health",
    "/ready",
    "/metrics",
}


def rows() -> list[tuple[str, str, str]]:
    out = []
    for route in main.app.routes:
        if not isinstance(route, (APIRoute, APIWebSocketRoute)):
            continue
        try:
            source = inspect.getsource(route.endpoint)
        except OSError:
            source = ""
        checks = sorted({re.sub(r"\s+", " ", c) for c in CHECK.findall(source)})
        method = min(route.methods) if isinstance(route, APIRoute) else "WS"
        out.append((method, route.path, "; ".join(checks)))
    return sorted(out, key=lambda r: (r[1], r[0]))


def main_() -> None:
    lines = [
        "# Matriz de autorización (generada)",
        "",
        "Generada por `backend/scripts/authorization_matrix.py` a partir de las rutas de la aplicación. No editar a mano.",
        "",
        "Lectura de `scope=` para personas: en la función `membership()`, un usuario (no una API key) solo está",
        'limitado por su rol mínimo; el `scope` se aplica únicamente a las claves API. Por eso `scope="usage:read"`',
        "permite a **cualquier miembro**, incluido un viewer, leer los totales de uso. Ver la sección de uso.",
        "",
        "| Método | Ruta | Comprobación en el handler |",
        "|---|---|---|",
    ]
    unchecked = []
    for method, path, check in rows():
        lines.append(f"| {method} | `{path}` | {check or '**ninguna**'} |")
        if not check and path not in NO_CHECK_BY_DESIGN:
            unchecked.append(path)
    if unchecked:
        raise SystemExit(
            f"endpoints without a membership check and not listed as by-design: {unchecked}"
        )
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(lines) - 6} routes)")


if __name__ == "__main__":
    main_()
