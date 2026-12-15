from datetime import date
import json
from backend.services.v2_backlog_reconciliation import reconcile_available_backlog,RECONCILE_SQL,ACTOR

def test_reconciliation_uses_only_available_backlog_and_audits():
    class Result:
        def scalar_one(self):return 3
    class Conn:
        def execute(self,sql,params):
            self.params=params
            return Result()
    conn=Conn()
    result=reconcile_available_backlog(conn,42,date(2026,12,1),{
        "OT-1-26":{"numero_ot":"OT-1-26","mes_fuente":date(2026,11,1)}
    },["OT-2-26"])
    assert result==3
    assert json.loads(conn.params["historical"])[0]["mes_fuente"]=="2026-11-01"
    assert conn.params["blocked"]==["OT-2-26"]
    assert conn.params["actor"]==ACTOR
    assert "b.estado_seguimiento='PENDIENTE_DISPONIBLE'" in RECONCILE_SQL
    assert "ps.estado<>'CERRADA'" in RECONCILE_SQL
    assert "g.observado_en DESC" in RECONCILE_SQL
    assert "upper(btrim(gs.activo_codigo))=upper(btrim(a.codigo))" in RECONCILE_SQL
    assert "upper(btrim(gs.plan_trabajo))=upper(btrim(o.plan_clave_software))" in RECONCILE_SQL
    assert "INSERT INTO programacion.google_sheet_sync_cambio_v2" in RECONCILE_SQL
    assert "UPDATE programacion.programacion_" not in RECONCILE_SQL

def test_open_planner_hides_reconciled_orders_but_preserves_saved_and_closed_rows():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"backend/services/v2_programming_runtime.py").read_text()
    assert "CAST(:is_closed AS boolean)=false AND current_item.id IS NULL" in source
    assert "b.finalizado_por='GOOGLE_SHEETS_CONCILIACION_BACKLOG'" in source
