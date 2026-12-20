"""Vigilante de silencio (stale_report): sondeo periódico de /api/devices,
independiente de los eventos deviceOffline/deviceUnknown de Traccar (cubre
el escenario de una conexión TCP semiabierta que nunca genera esos eventos,
como el incidente del 2026-12-18 con el SinoTrack ST-906L)."""

import asyncio
from datetime import datetime, timezone

from conftest import StubTraccarClient, make_payload, post_event

DEVICE_KEY = "1234567890"


def _iso(clock, minutes_ago=0):
    return datetime.fromtimestamp(clock.now - minutes_ago * 60, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")


def _device(last_update, key=DEVICE_KEY, position_id=10):
    return {"id": 1, "uniqueId": key, "name": "SinoTrack ST-906L", "status": "unknown",
            "lastUpdate": last_update, "positionId": position_id, "disabled": False}


async def _drain(app):
    await asyncio.gather(*list(app.state.send_tasks), return_exceptions=True)


async def test_silencio_prolongado_dispara_un_aviso(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build(traccar_client=stub)
    stub.all_devices = [_device(_iso(clock, 16))]
    stub.positions = {10: {"latitude": -17.78, "longitude": -63.18}}

    await app.state.stale_watcher.check()
    await _drain(app)

    assert len(rec.sent) == 1
    topic, title, body, category, click = rec.sent[0]
    assert category == "urgent"
    assert "Silencio prolongado" in title
    assert "Sin reportar desde" in body and "15 min" in body
    assert "openstreetmap.org" in click


async def test_silencio_sigue_no_repite(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build(traccar_client=stub)
    stub.all_devices = [_device(_iso(clock, 16))]

    await app.state.stale_watcher.check()
    clock.advance(5)
    await app.state.stale_watcher.check()
    await _drain(app)

    assert len(rec.sent) == 1


async def test_vuelve_a_reportar_avisa_recuperacion(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build(traccar_client=stub)
    stub.all_devices = [_device(_iso(clock, 16))]
    await app.state.stale_watcher.check()
    await _drain(app)
    rec.sent.clear()

    clock.advance(1)
    stub.all_devices = [_device(_iso(clock, 0))]   # acaba de reportar
    await app.state.stale_watcher.check()
    await _drain(app)

    assert len(rec.sent) == 1
    topic, title, body, category, click = rec.sent[0]
    assert category == "info"
    assert "Volvió a reportar" in title
    assert "min de silencio" in body


async def test_dispositivo_sin_last_update_no_hace_nada(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build(traccar_client=stub)
    stub.all_devices = [_device(None)]

    await app.state.stale_watcher.check()

    assert rec.sent == []


async def test_api_caida_no_avisa(build):
    stub = StubTraccarClient(api_down=True)
    app, rec, clock, _, _ = build(traccar_client=stub)

    await app.state.stale_watcher.check()

    assert rec.sent == []


async def test_no_duplica_con_offline_sustained(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build(traccar_client=stub)
    offline_time = _iso(clock, 16)

    await post_event(app, make_payload("deviceOffline", unique_id=DEVICE_KEY, event_time=offline_time))
    clock.advance(16)
    app.state.scheduler.check_due()
    await _drain(app)
    assert len(rec.sent) == 1          # solo offline_sustained

    stub.all_devices = [_device(offline_time)]   # mismo lastUpdate que marcó offline_sustained
    await app.state.stale_watcher.check()
    await _drain(app)

    assert len(rec.sent) == 1          # stale_report no repite el mismo episodio


async def test_regla_desactivada_no_hace_nada(build):
    stub = StubTraccarClient()
    app, rec, clock, _, _ = build({"special": {"stale_report": {"enabled": False}}},
                                   traccar_client=stub)
    stub.all_devices = [_device(_iso(clock, 16))]

    await app.state.stale_watcher.check()

    assert rec.sent == []
