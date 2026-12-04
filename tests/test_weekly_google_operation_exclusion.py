"""Google Sheets operations are excluded, never silently annulled or reprogrammed."""
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook

from backend.services import v2_closure_service as closure
from backend.services.v2_progress_service import aggregate_progress


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows


class _Connection:
    def __init__(self, data):
        self.data = data

    def execute(self, query, params=None):
        sql = str(query)
        if "FROM programacion.programacion_semanal_v2 ps WHERE ps.id=:id" in sql:
            return _Result([self.data["week"]])
        if "FROM programacion.google_sheet_sync_run_v2" in sql:
            return _Result([self.data["run"]])
        if "FROM programacion.programacion_item_v2 pi" in sql:
            return _Result(self.data["source_items"])
        raise AssertionError(sql[:250])

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Engine:
    def __init__(self, data):
        self.data = data

    def connect(self):
        return _Connection(self.data)


def _book(rows):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["Orden", "Activo", "PlanTrabajo", "Estado"])
    for row in rows:
        sheet.append(row)
    data = BytesIO()
    wb.save(data)
    return data.getvalue()


def test_google_source_classifies_operation_as_excluded_without_changing_plan(monkeypatch):
    data = {
        "week": {
            "id": 67, "semana_inicio": date(2026, 11, 26),
            "semana_fin": date(2026, 12, 2), "especialidad": "ELE",
            "estado": "GUARDADA",
        },
        "run": {
            "id": 42, "terminado_en": datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc),
        },
        "source_items": [
            {
                "programacion_item_id": 100, "numero_ot": "OT-12979-26",
                "activo_codigo": "BA-SI-PR-AL05-BO03",
                "plan_clave_software": "44-RUTINA ELÉCTRICA SEMESTRAL MOTOR MEDICION DE RESISTENCIA",
                "fuente_estado": "PENDIENTE",
                "fuente_activo": "BA-SI-PR-AL05-BO03",
                "fuente_plan": "44-OPERACIÓN - RUTINA ELÉCTRICA SEMESTRAL MOTOR CONSUMO",
                "fuente_operacion": True, "historico_finalizada": None,
            },
            {
                "programacion_item_id": 101, "numero_ot": "OT-99998-26",
                "activo_codigo": "BA-EM-S1",
                "plan_clave_software": "INSPECCIÓN ELÉCTRICA",
                "fuente_estado": "FINALIZADA", "fuente_activo": "BA-EM-S1",
                "fuente_plan": "INSPECCIÓN ELÉCTRICA",
                "fuente_operacion": False, "historico_finalizada": None,
            },
        ],
    }
    monkeypatch.setattr(closure, "get_engine", lambda: _Engine(data))
    file_bytes, source = closure._api_closure_calendar(67)
    rows = list(load_workbook(BytesIO(file_bytes)).active.values)
    assert len(rows) == 3
    assert rows[1] == (
        "OT-12979-26", "BA-SI-PR-AL05-BO03",
        "44-RUTINA ELÉCTRICA SEMESTRAL MOTOR MEDICION DE RESISTENCIA",
        "EXCLUIDA_OPERACION",
    )
    assert rows[2][-1] == "FINALIZADA"
    assert source["excluidas_operacion"] == 1
    assert source["from_month"] == 1
    assert source["programmed"] == 2


def test_preview_prioritizes_google_operation_over_manual_completed_status():
    matched = {"estado": "EXCLUIDA_OPERACION"}
    decision = closure._effective_closure_state(
        matched, "OT_EQUIPO_PLAN",
        {"estado": "FINALIZADA", "comentario": "Antes del cambio de plan"},
    )
    assert decision["state"] == "EXCLUIDA_OPERACION"
    assert not decision["manual"]


def test_progress_keeps_historical_count_but_excludes_operations_from_denominator():
    week = {
        "id": 67, "especialidad": "ELE", "estado": "CERRADA",
        "semana_inicio": date(2026,11,26), "semana_fin": date(2026,12,2),
    }
    records = [
        {"orden_mantenimiento_id": 1, "programacion_id": 67,
         "hh_programadas": 5, "estado_cierre": "EXCLUIDA_OPERACION",
         "anulado": False, "finalizado": None, "origen_backlog": False,
         "numero_ot": "OT-12979-26", "especialidad": "ELE", "periodo":date(2026,11,1)},
        {"orden_mantenimiento_id": 2, "programacion_id": 67,
         "hh_programadas": 3, "estado_cierre": "FINALIZADA",
         "anulado": False, "finalizado": True, "origen_backlog": False,
         "numero_ot": "OT-99998-26", "especialidad": "ELE", "periodo":date(2026,11,1)},
    ]
    result = aggregate_progress([week], records, 2, date(2026,11,1))
    summary = result["weeks"][0]
    assert summary["programmed"] == 2
    assert summary["excluded_operation"] == 1
    assert summary["finalized"] == 1
    assert summary["pending"] == 0
    assert summary["progress_ot_pct"] == 100.0
    assert summary["progress_hh_pct"] == 100.0
    assert not result["unresolved"]


def test_close_uses_dedicated_backlog_state_never_annulled():
    root=Path(__file__).resolve().parents[1]
    code=(root/"backend/services/v2_closure_service.py").read_text(encoding="utf-8")
    assert "operation_excluded_ids.append" in code
    assert "estado_cierre='EXCLUIDA_OPERACION'" in code
    assert "estado_seguimiento='EXCLUIDA_OPERACION'" in code
    assert 'if filename != "GOOGLE_SHEETS_API":' in code
    assert "AND gs.es_operacion=true" in code
    assert "operation_excluded_ids" not in code[code.index("carry_ids = list"):code.index("if carry_ids:")]


def test_app_displays_excluded_operations_in_preview_and_stored_week():
    root=Path(__file__).resolve().parents[1]
    ui=(root/"frontend/src/components/WeeklyClosure.jsx").read_text(encoding="utf-8")
    assert "preview.summary.excluded_operation" in ui
    assert 'r.estado_cierre === "EXCLUIDA_OPERACION"' in ui
    assert "EXCLUIDA · OPERACIÓN" in ui


def test_backlog_check_allows_operation_classification_not_deletion():
    root=Path(__file__).resolve().parents[1]
    sql=(root/"supabase/migrations/20261204120500_backlog_excluida_operacion.sql").read_text(encoding="utf-8")
    assert "'EXCLUIDA_OPERACION'" in sql
    assert "DELETE FROM programacion" not in sql
