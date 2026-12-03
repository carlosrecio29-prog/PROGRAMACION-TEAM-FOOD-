"""Regression for updating a previously ended, but never closed, operational week.

The month is assigned by the saved Thursday start, not the Wednesday finish.
These checks do not write to Supabase or exercise the Apps Script connector.
"""
from datetime import date
from pathlib import Path

import pytest

from backend.services import v2_sheet_sync_service as service


def test_november_remains_eligible_in_december_if_week_is_guardada(monkeypatch):
    monkeypatch.setattr(service, "_period_today", lambda: date(2026, 12, 1))
    monkeypatch.setattr(service, "_past_period_still_open", lambda p: p == date(2026, 11, 1))
    assert service._validate_active_period(2026, 11) == date(2026, 11, 1)
    assert service._validate_active_period(2026, 12) == date(2026, 12, 1)


def test_no_old_month_after_formal_closure_and_no_future(monkeypatch):
    monkeypatch.setattr(service, "_period_today", lambda: date(2026, 12, 1))
    monkeypatch.setattr(service, "_past_period_still_open", lambda _: False)
    with pytest.raises(service.SheetSyncError, match="programación"):
        service._validate_active_period(2026, 11)
    with pytest.raises(service.SheetSyncError, match="futuros"):
        service._validate_active_period(2027, 1)
    with pytest.raises(service.SheetSyncError, match="noviembre"):
        service._validate_active_period(2026, 10)


def test_old_month_eligibility_uses_open_week_and_unchanged_month_closure(monkeypatch):
    calls = []

    class Cursor:
        def scalar(self):
            return True

    class Connection:
        def execute(self, sql, params):
            calls.append((str(sql), params))
            return Cursor()
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    class Engine:
        def connect(self):
            return Connection()

    monkeypatch.setattr(service, "get_engine", lambda: Engine())
    assert service._past_period_still_open(date(2026, 11, 1))
    sql, params = calls[0]
    assert "ps.estado IN ('GUARDADA','CERRADA')" in sql
    assert "ps.semana_inicio >= :period" in sql
    assert "cm.periodo=:period AND cm.estado <> 'ABIERTO'" in sql
    assert params["period"] == date(2026, 11, 1)


def test_agent_picks_up_november_pending_request_not_december(monkeypatch):
    class Cursor:
        def mappings(self):
            return [
                {"id": 100, "periodo": date(2026, 11, 1)},
                {"id": 101, "periodo": date(2026, 12, 1)},
            ]

    class Connection:
        def execute(self, sql, params):
            query = str(sql)
            assert "sr.periodo<=:current" in query
            assert "ps.estado IN ('GUARDADA','CERRADA')" in query
            assert "cm.estado <> 'ABIERTO'" in query
            assert params["current"] == date(2026, 12, 1)
            return Cursor()
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    class Engine:
        def connect(self):
            return Connection()

    monkeypatch.setattr(service, "_period_today", lambda: date(2026, 12, 1))
    monkeypatch.setattr(service, "get_engine", lambda: Engine())
    result = service.pending_sheet_sync_requests()
    assert result["requests"] == [
        {"id": 100, "year": 2026, "month": 11},
        {"id": 101, "year": 2026, "month": 12},
    ]


def test_verification_can_use_current_agents_heartbeat_for_old_open_week(monkeypatch):
    class Cursor:
        def mappings(self):
            return self
        def first(self):
            return {
                "agente_activo": True, "fuente_verificada": True,
                "preflight_resumen": {"filas": 22, "unicas": 22},
            }

    class Conn:
        def execute(self, sql, params):
            assert "preflight_periodo IN (:period,:current_period)" in str(sql)
            assert params == {
                "period": date(2026, 11, 1),
                "current_period": date(2026, 12, 1)
            }
            return Cursor()

    monkeypatch.setattr(service, "_period_today", lambda: date(2026, 12, 1))
    assert service._agent_state(Conn(), date(2026, 11, 1))["fuente_verificada"]


def test_week_snapshots_not_limited_to_last_seven_days():
    source = Path(__file__).resolve().parents[1] / "backend/services/v2_sheet_sync_service.py"
    code = source.read_text(encoding="utf-8")
    snapshots = code[code.index("def _week_snapshots("):code.index("\ndef sync_month(", code.index("def _week_snapshots("))]
    assert "AND estado = 'GUARDADA'" in snapshots
    assert "AND semana_fin >= (:today - INTERVAL '7 days')" not in snapshots
    assert "La fuente solicitada" not in snapshots  # remains normal sync snapshot logic


def test_push_older_month_requires_manual_request_and_safe_data_volume():
    root = Path(__file__).resolve().parents[1]
    api = (root / "api/index.py").read_text(encoding="utf-8")
    service_source = (root / "backend/services/v2_sheet_sync_service.py").read_text(encoding="utf-8")
    assert 'if period<current_period and body.request_id is None:' in api
    assert 'ensure_pending_sheet_request(body.request_id,period)' in api
    assert 'if not states:' in service_source
    assert 'len(states) < int(prior_total * 0.8)' in service_source


def test_historical_backlog_query_keeps_last_month_open_weeks():
    root = Path(__file__).resolve().parents[1]
    source = (root / "backend/services/v2_sheet_sync_service.py").read_text(encoding="utf-8")
    start = source.index("def eligible_historical_backlog_targets(")
    end = source.index("\ndef pending_sheet_sync_requests(", start)
    code = source[start:end]
    assert "ps.semana_inicio>=DATE '2026-11-01'" in code
    assert "ps.estado='GUARDADA'" in code
    assert "ps.semana_fin>=(:today - INTERVAL '7 days')" not in code
    assert "date_trunc('month',ps.semana_inicio)::date" in code


def test_tracking_panel_explains_open_week_late_updates():
    root = Path(__file__).resolve().parents[1]
    source = (root / "frontend/src/components/WeeklyTracking.jsx").read_text(encoding="utf-8")
    assert 'programming?.programming?.estado === "GUARDADA"' in source
    assert "aunque hayan pasado las fechas del corte" in source


def test_probe_does_not_label_december_rows_as_november_rows():
    root = Path(__file__).resolve().parents[1]
    backend = (root / "backend/services/v2_sheet_sync_service.py").read_text(encoding="utf-8")
    frontend = (root / "frontend/src/components/WeeklyTracking.jsx").read_text(encoding="utf-8")
    assert '"periodo_agente": str(agent.get("preflight_periodo") or period)' in backend
    assert "result.periodo_agente !== result.periodo" in frontend
    assert "se verificará al sincronizar" in frontend
