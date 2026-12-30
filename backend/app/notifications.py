"""Outbound email: workspace invitations and password resets.

Selection mirrors ``app.storage``: a provider is picked once from configuration
and the module-level singleton is used everywhere. ``ConsoleEmailProvider`` is the
default so local development and tests never need real SMTP credentials; it is
rejected in staging/production by ``Settings.validate_runtime_configuration``.
"""

import logging
import smtplib
from email.message import EmailMessage
from typing import ClassVar, Protocol

from app.core import settings

logger = logging.getLogger("docmind.email")


class EmailProvider(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


class ConsoleEmailProvider:
    """Logs the message instead of sending it. Development/test only."""

    sent: ClassVar[list[tuple[str, str, str]]] = []

    def send(self, to: str, subject: str, body: str) -> None:
        ConsoleEmailProvider.sent.append((to, subject, body))
        logger.info("email.console to=%s subject=%s", to, subject)


class SMTPEmailProvider:
    def send(self, to: str, subject: str, body: str) -> None:
        config = settings()
        if not config.smtp_host:
            raise RuntimeError("SMTP_HOST is not configured")
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = config.smtp_from
        message["To"] = to
        message.set_content(body)
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=10) as server:
            if config.smtp_use_tls:
                server.starttls()
            if config.smtp_username:
                password = config.smtp_password.get_secret_value() if config.smtp_password else ""
                server.login(config.smtp_username, password)
            server.send_message(message)


def build_email_provider() -> EmailProvider:
    return SMTPEmailProvider() if settings().smtp_host else ConsoleEmailProvider()


email_provider: EmailProvider = build_email_provider()


_ROLE_NAMES = {"OWNER": "propietario", "ADMIN": "administrador", "MEMBER": "miembro", "VIEWER": "lector"}


def _closing() -> str:
    support = settings().support_email
    help_line = f"¿Tienes dudas? Escríbenos a {support}.\n\n" if support else ""
    return f"{help_line}Saludos,\nEl equipo de DocMind AI\n"


def invitation_email(organization_name: str, inviter_email: str, role: str, accept_url: str) -> tuple[str, str]:
    subject = f"Te invitaron a {organization_name} en DocMind AI"
    body = (
        "Hola:\n\n"
        f"{inviter_email} te invitó a unirte a «{organization_name}» en DocMind AI "
        f"con el rol de {_ROLE_NAMES.get(role.upper(), role.lower())}.\n\n"
        f"Acepta la invitación aquí: {accept_url}\n\n"
        "Si aún no tienes una cuenta, podrás crearla desde ese enlace con este mismo correo. "
        f"El enlace vence en {settings().invitation_expiry_hours} horas.\n\n"
        "Si no esperabas esta invitación, puedes ignorar este mensaje.\n\n"
        f"{_closing()}"
    )
    return subject, body


def password_reset_email(reset_url: str) -> tuple[str, str]:
    subject = "Restablece tu contraseña en DocMind AI"
    body = (
        "Hola:\n\n"
        "Recibimos una solicitud para restablecer la contraseña de tu cuenta en DocMind AI.\n\n"
        f"Crea una contraseña nueva aquí: {reset_url}\n\n"
        f"El enlace vence en {settings().password_reset_expiry_minutes} minutos y solo se puede usar una vez.\n\n"
        "Si no pediste este cambio, puedes ignorar este mensaje: tu contraseña sigue siendo la misma.\n\n"
        f"{_closing()}"
    )
    return subject, body
