"""Zona horaria única del gateway, compartida por reglas y notificaciones."""

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/La_Paz")


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    """Parsea una marca de tiempo ISO-8601 de la API de Traccar (admite 'Z')."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
