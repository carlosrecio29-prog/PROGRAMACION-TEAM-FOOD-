"""El panel distingue una conexión caducada de un agente nunca instalado."""
from datetime import date
from pathlib import Path

import pytest

from backend.services import v2_sheet_sync_service as service


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Engine:
    def connect(self):
        return _Conn()


def test_stale_agent_does_not_claim_it_never_connected(monkeypatch):
    monkeypatch.setattr(service, "_validate_active_period", lambda y, m: date(y, m, 1))
    monkeypatch.setattr(service, "get_engine", lambda: _Engine())
    monkeypatch.setattr(
        service, "_agent_state",
        lambda conn, period: {
            "agente_activo": False,
            "ultimo_contacto": "2026-12-03 16:00:04+00",
            "fuente_verificada": True,
        },
    )
    with pytest.raises(service.SheetSyncError, match="se conectó anteriormente") as err:
        service.probe_sheet_source(2026, 11)
    assert "últimos 20 minutos" in str(err.value)
    assert "Activadores" in str(err.value)


def test_never_connected_agent_gets_first_run_instructions(monkeypatch):
    monkeypatch.setattr(service, "_validate_active_period", lambda y, m: date(y, m, 1))
    monkeypatch.setattr(service, "get_engine", lambda: _Engine())
    monkeypatch.setattr(
        service, "_agent_state",
        lambda conn, period: {"agente_activo": False, "ultimo_contacto": None},
    )
    with pytest.raises(service.SheetSyncError, match="primer contacto") as err:
        service.probe_sheet_source(2026, 11)
    assert "cekActivarSincronizacion" in str(err.value)


def test_tracking_warns_with_last_contact_but_preserves_completed_sync():
    root = Path(__file__).resolve().parents[1]
    component = (root / "frontend/src/components/WeeklyTracking.jsx").read_text(encoding="utf-8")
    assert "sheetSync?.agente_ultimo_contacto" in component
    assert "when(sheetSync.agente_ultimo_contacto)" in component
    assert "más de 20 minutos sin enviar señales" in component
    assert "sincronizaciones anteriores permanecen guardadas" in component
    assert "El agente de Google aún no está conectado" not in component
    assert "sheetSync.ultima.ots_validas" in component
