"""La carga grande usa escrituras SQL por lotes sin cambiar cierres previos."""
import json
from datetime import date
from pathlib import Path

from backend.services import v2_sheet_sync_service as service


class Result:
    def __init__(self, values=None):
        self.values = values if values is not None else []

    def __iter__(self):
        return iter(self.values)

    def mappings(self):
        return self

    def scalars(self):
        return self

    def all(self):
        return self.values

    def scalar_one(self):
        return self.values[0]

    def scalar(self):
        return self.values[0] if self.values else None


class FakeConnection:
    def __init__(self):
        self.statements = []
        self.inserted = []
        self.asset_upserts = []
        self.op_details = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        sql = str(statement)
        params = params or {}
        self.statements.append((sql, params))
        if "pg_try_advisory_xact_lock" in sql:
            return Result([True])
        if "SELECT estado FROM programacion.cierre_mensual_v2" in sql:
            return Result()
        if "INSERT INTO programacion.google_sheet_sync_run_v2(periodo,origen,estado)" in sql:
            return Result([81])
        if "SELECT id,codigo FROM programacion.activo" in sql and "WHERE upper" not in sql:
            return Result([{"id": 1, "codigo": "BA-EXIST-01"}])
        if "SELECT id,grupo,plan_trabajo" in sql:
            return Result([{
                "id": 8, "grupo": "44", "plan_trabajo": "REVISION",
                "descripcion_plan_trabajo": "REVISION",
                "orden_tipo": "PREV", "es_operacion": False,
            }])
        if "SELECT o.id,o.numero_ot,o.periodo" in sql:
            return Result()
        if "SELECT numero_ot,estado FROM programacion.google_sheet_ot_estado_v2" in sql:
            return Result()
        if "SELECT numero_ot FROM programacion.operacion_exclusion_detalle_v2" in sql:
            return Result()
        if "INSERT INTO programacion.activo(" in sql:
            self.asset_upserts.extend(json.loads(params["payload"]))
            return Result()
        if "WHERE upper(btrim(codigo)) = ANY" in sql:
            return Result([{"id": 2, "codigo": "BA-NUEVO-DEC"}])
        if "INSERT INTO programacion.orden_mantenimiento(" in sql:
            orders = json.loads(params["payload"])
            self.inserted.extend(orders)
            return Result([
                {"id": 400+i, "numero_ot": o["ot"]}
                for i, o in enumerate(orders)
            ])
        if "INSERT INTO programacion.operacion_exclusion_detalle_v2(" in sql:
            self.op_details.extend(json.loads(params["payload"]))
            return Result()
        if "INSERT INTO programacion.google_sheet_ot_estado_v2(" in sql:
            return Result()
        if "SELECT count(*) FROM audit" in sql and "UPDATE programacion.backlog_v2" in sql:
            return Result([0])
        if "INSERT INTO programacion.google_sheet_sync_cambio_v2(" in sql:
            return Result()
        if "INSERT INTO programacion.operacion_exclusion_periodo_v2(" in sql:
            return Result()
        if "UPDATE programacion.google_sheet_sync_run_v2" in sql:
            return Result()
        raise AssertionError("Unexpected SQL: " + sql[:140])


class FakeEngine:
    def __init__(self):
        self.connection = FakeConnection()

    def begin(self):
        return self.connection


def test_big_month_batch_is_atomic_and_skips_operations(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    monkeypatch.setattr(service, "_past_period_still_open", lambda _: True)
    monkeypatch.setattr(service, "_week_snapshots", lambda *args: 0)

    header = [
        "MES", "# DE ORDEN", "ESPECIALIDAD", "CODIGO",
        "ESTADO", "PLAN DE TRABAJO", "ANO"
    ]
    records = [
        ["DICIEMBRE", "OT-200001-26", "ELE", "BA-EXIST-01",
         "PENDIENTE", "44-REVISION", "2026"],
        ["DICIEMBRE", "OT-200002-26", "ELE", "BA-NUEVO-DEC",
         "PENDIENTE", "44-REVISION", "2026"],
        ["DICIEMBRE", "OT-200003-26", "ELE", "BA-EXIST-01",
         "PENDIENTE", "44-OPERACION MOTOR", "2026"],
    ]
    result = service.sync_month(
        year=2026, month=12, trigger="MANUAL", values=[header, *records]
    )
    assert result["ok"] is True
    assert result["nuevas"] == 2
    assert result["operaciones"] == 1
    assert len(engine.connection.asset_upserts) == 1
    assert len(engine.connection.inserted) == 2
    assert len(engine.connection.op_details) == 1

    sql_list = [sql for sql, _ in engine.connection.statements]
    assert sum("INSERT INTO programacion.activo(" in s for s in sql_list) == 1
    assert sum("INSERT INTO programacion.orden_mantenimiento(" in s for s in sql_list) == 1
    assert sum("INSERT INTO programacion.operacion_exclusion_detalle_v2(" in s for s in sql_list) == 1
    assert sum("INSERT INTO programacion.operacion_exclusion_periodo_v2(" in s for s in sql_list) == 1
    assert not any("UPDATE programacion.programacion_item_v2" in s for s in sql_list)
    assert not any("UPDATE programacion.programacion_semanal_v2" in s for s in sql_list)


def test_batches_limit_payload_without_omitting_rows():
    items = [{"ot": str(i)} for i in range(1001)]
    chunks = list(service._chunks(items, 400))
    assert list(map(len, chunks)) == [400,400,201]
    assert [x for group in chunks for x in group] == items


def test_original_period_guards_and_rollback_scope_are_preserved():
    source = (Path(__file__).resolve().parents[1] /
              "backend/services/v2_sheet_sync_service.py").read_text(encoding="utf-8")
    month = source[source.index("def sync_month("):source.index("\ndef weekly_finalized_outside_programming(")]
    assert "with engine.begin() as conn:" in month
    assert "pg_try_advisory_xact_lock" in month
    assert "month_close" in month
    assert "ON CONFLICT (source_key) DO NOTHING" in month
    assert "existing_operations" in month
    assert "_week_snapshots(conn,period,today,states,trigger,historical)" in month
