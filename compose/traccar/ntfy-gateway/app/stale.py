"""Vigilante de silencio ("stale_report"): aviso si un dispositivo no reporta
en N minutos, independiente de los eventos deviceOffline/deviceUnknown de
Traccar. Cubre el caso de una conexión TCP semiabierta que nunca genera esos
eventos (incidente del 2026-12-18, SinoTrack ST-906L): sondea periódicamente
GET /api/devices?all=true en vez de depender de event.forward.

Sin estado en memoria: cada ciclo consulta la API y SQLite directamente (bajo
volumen), así que no necesita restaurar nada al reiniciar el gateway. Un solo
aviso por episodio de silencio: el lastUpdate ya avisado se persiste en
SQLite (State.set_stale_notified) y se compara por valor. El mismo mecanismo
evita duplicar con offline_sustained: si ese temporizador ya marcó el
episodio actual (OfflineScheduler._fire), este vigilante lo detecta y no
vuelve a avisar.
"""

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from .tz import parse_iso
from .traccar_client import device_key_of

log = logging.getLogger(__name__)

_EPISODE_TOLERANCE_SECONDS = 1.0


@dataclass
class StaleInfo:
    device_key: str
    device_name: str
    last_update: str
    minutes: int
    position: Optional[dict] = None
    category: str = "urgent"
    silence_seconds: float = 0.0


class StaleWatcher:
    def __init__(self, stale_minutes: int, clock: Callable[[], float], state,
                 traccar_client, rule_fn: Callable[[str], dict],
                 on_fire: Callable[[StaleInfo], None],
                 on_recovered: Callable[[StaleInfo], None]):
        self._minutes = stale_minutes
        self._clock = clock
        self._state = state
        self._client = traccar_client
        self._rule_fn = rule_fn
        self._on_fire = on_fire
        self._on_recovered = on_recovered

    async def check(self) -> None:
        devices = await self._client.list_statuses()
        if devices is None:
            log.debug("stale_report: la API de Traccar no respondió; ciclo omitido")
            return
        now = self._clock()
        threshold = self._minutes * 60.0
        for device in devices:
            await self._check_one(device, now, threshold)

    async def _check_one(self, device: dict, now: float, threshold: float) -> None:
        dt = parse_iso(device.get("lastUpdate"))
        if dt is None:
            return  # nunca reportó

        device_key = device_key_of(device)
        rule = self._rule_fn(device_key)
        if not rule.get("enabled"):
            return

        last_ts = dt.timestamp()
        notified_ts = self._state.get_stale_notified(device_key)
        name = device.get("name") or device_key
        silence = now - last_ts

        if silence >= threshold:
            if notified_ts is not None and abs(notified_ts - last_ts) < _EPISODE_TOLERANCE_SECONDS:
                return  # mismo episodio ya avisado (por este vigilante u offline_sustained)
            position = await self._client.get_position(device.get("positionId"))
            self._state.set_stale_notified(device_key, last_ts)
            log.info("stale_report: %s sin reportar desde %s (>%d min)",
                      name, device.get("lastUpdate"), self._minutes)
            self._on_fire(StaleInfo(device_key=device_key, device_name=name,
                                     last_update=device.get("lastUpdate"), minutes=self._minutes,
                                     position=position, category=rule.get("category", "urgent")))
        elif notified_ts is not None and abs(notified_ts - last_ts) >= _EPISODE_TOLERANCE_SECONDS:
            self._state.clear_stale_notified(device_key)
            silence_seconds = max(0.0, last_ts - notified_ts)
            log.info("stale_report: %s volvió a reportar tras %.0f min de silencio",
                      name, silence_seconds / 60.0)
            self._on_recovered(StaleInfo(device_key=device_key, device_name=name,
                                          last_update=device.get("lastUpdate"), minutes=self._minutes,
                                          silence_seconds=silence_seconds))
