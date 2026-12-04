"""Que el retraso del heartbeat no impida pedir una carga mensual segura."""
from datetime import date
from pathlib import Path

import pytest

from backend.services import v2_sheet_sync_service as service


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value

    def scalar_one(self):
        return self.value


class _Conn:
    def __init__(self):
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        self.queries.append((str(sql), params))
        if "SELECT estado FROM programacion.cierre_mensual_v2" in str(sql):
            return _Result(None)
        if "INSERT INTO programacion.google_sheet_sync_request_v2" in str(sql):
            return _Result(19)
        raise AssertionError("No other database writes are allowed")


class _Engine:
    def __init__(self):
        self.connection = _Conn()

    def begin(self):
        return self.connection


def _setup(monkeypatch, *, source_verified, active=False):
    engine = _Engine()
    monkeypatch.setattr(service, "_validate_active_period", lambda y, m: date(y, m, 1))
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    monkeypatch.setattr(service, "_agent_state", lambda conn, month: {
        "agente_activo": active,
        "fuente_verificada": source_verified,
        "ultimo_contacto": "2026-12-04 18:49:58+00",
        "preflight_resumen": {"filas": 1457, "unicas": 1390, "operaciones": 496}
    })
    return engine


def test_can_queue_december_with_verified_source_and_stale_heartbeat(monkeypatch):
    engine = _setup(monkeypatch, source_verified=True, active=False)
    result = service.queue_manual_sheet_sync(2026, 12)
    assert result["solicitud_id"] == 19
    assert result["estado"] == "PENDIENTE"
    assert result["agente_activo"] is False
    assert "cekAtenderSolicitudes" in result["mensaje"]
    assert len(engine.connection.queries) == 2
    assert "INSERT INTO programacion.google_sheet_sync_request_v2" in engine.connection.queries[1][0]


def test_never_queue_if_sheet_preflight_is_invalid(monkeypatch):
    engine = _setup(monkeypatch, source_verified=False, active=True)
    with pytest.raises(service.SheetSyncError, match="no verificó"):
        service.queue_manual_sheet_sync(2026, 12)
    assert len(engine.connection.queries) == 1


def test_monthly_ui_distinguishes_source_preflight_from_last_completed_run():
    path = Path(__file__).resolve().parents[1] / "frontend/src/components/MonthlyOrdersSync.jsx"
    source = path.read_text(encoding="utf-8")
    assert "fuente_resumen_preflight" in source
    assert "Último contacto" in source
    assert "cekAtenderSolicitudes" in source
    assert "ÚLTIMA SINCRONIZACIÓN COMPLETADA" in source
    assert "Cargar OT desde Google Sheets" in source
