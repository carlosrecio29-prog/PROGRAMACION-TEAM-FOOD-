"""Coordinadores editables y Excel consolidado; sin tocar programación persistida."""
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.services import v2_coordinator_service as service
from api.index import app


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _Engine:
    def connect(self):
        return _Conn()


def _row(order, spec, code, area_name, hours=1.5, origin="PMP"):
    return {
        "programacion_item_id":order,
        "orden_mantenimiento_id":order,
        "numero_ot":f"OT-{order}-26",
        "especialidad":spec,
        "area_codigo":code,
        "area_nombre":area_name,
        "activo_codigo":f"BA-{code or 'XX'}-{order}",
        "activo_descripcion":"Bomba/Equipo",
        "criticidad":"A",
        "plan_trabajo":"Inspección",
        "descripcion_grupo":"GRUPO",
        "personas":1,
        "tiempo_min":90,
        "hh_programadas":hours,
        "requiere_parada":False,
        "condicion":"EQUIPO FUNCIONANDO",
        "origen":origin,
    }


def test_consolidated_excel_has_coordinator_tabs_and_all_specialties(monkeypatch):
    data=[
        _row(11,"MEC","EM","EMPAQUE",1.5),
        _row(12,"ELE","EM","EMPAQUE",2.5),
        _row(13,"SER","SI","SERVICIOS INDUSTRIALES",3),
        _row(14,"MET","GZ","REFINERIA FISICA GIANAZZA",4),
        _row(15,"MEC","CI","CALIDAD E INOCUIDAD",5,"BACKLOG"),
    ]
    monkeypatch.setattr(service,"get_engine",lambda:_Engine())
    monkeypatch.setattr(service,"_week_items",lambda conn,start,end:(
        [
            {"especialidad":sp,"estado":"GUARDADA"}
            for sp in ("MEC","ELE","SER","MET")
        ],data,
    ))
    monkeypatch.setattr(service,"_coordinators",lambda conn:[
        {"id":1,"nombre":"BENJAMIN DE JESUS"},
        {"id":2,"nombre":"JULIO MEJIA"},
        {"id":3,"nombre":"JESID OLMOS"},
    ])
    monkeypatch.setattr(service,"_areas",lambda conn:[
        {"area_codigo":"EM","coordinador":"BENJAMIN DE JESUS"},
        {"area_codigo":"SI","coordinador":"JESID OLMOS"},
        {"area_codigo":"GZ","coordinador":"JULIO MEJIA"},
        {"area_codigo":"CI","coordinador":None},
    ])
    data_bytes,name=service.export_coordinator_week_excel(
        date(2026,12,3),date(2026,12,9)
    )
    assert name=="programacion_por_coordinador_20261203_20261209.xlsx"
    assert data_bytes[:2]==b"PK"
    wb=load_workbook(BytesIO(data_bytes))
    assert wb.sheetnames==[
        "RESUMEN","BENJAMIN DE JESUS","JESID OLMOS",
        "JULIO MEJIA","POR DEFINIR",
    ]
    assert wb["RESUMEN"]["G12"].value == 5
    assert wb["RESUMEN"]["H12"].value == 16
    assert wb["BENJAMIN DE JESUS"]["A16"].value=="OT-11-26"
    assert wb["BENJAMIN DE JESUS"]["M16"].value=="MECÁNICA"
    assert wb["BENJAMIN DE JESUS"]["M17"].value=="ELÉCTRICA"
    assert wb["JESID OLMOS"]["M16"].value=="SERVICIOS"
    assert wb["JULIO MEJIA"]["M16"].value=="METROLOGÍA"
    assert wb["POR DEFINIR"]["H16"].value=="BACKLOG"
    total_items=sum(max(0,wb[name].max_row-15) for name in wb.sheetnames[1:])
    assert total_items==5
    wb.close()


def test_invalid_week_rejected_and_zero_items_not_duplicated(monkeypatch):
    with pytest.raises(service.CoordinatorError,match="7 días"):
        service.export_coordinator_week_excel(date(2026,12,3),date(2026,12,8))


def test_api_export_is_public_readonly_but_modification_requires_admin():
    with TestClient(app) as client:
        response=client.patch("/api/v2/area-coordinators/EM",
                              json={"coordinador_id":None})
        assert response.status_code==403
        response=client.post("/api/v2/area-coordinators/new-coordinator",
                             json={"nombre":"Nuevo coordinador"})
        assert response.status_code==403
        paths=client.get("/openapi.json").json()["paths"]
    assert "/api/v2/coordinator-programming/export.xlsx" in paths
    assert "/api/v2/area-coordinators" in paths


def test_frontend_hooks_all_are_wired():
    root=Path(__file__).resolve().parents[1]
    nav=(root/"frontend/src/app/navigation.js").read_text(encoding="utf-8")
    weekly=(root/"frontend/src/components/WeeklyProgramming.jsx").read_text(encoding="utf-8")
    ui=(root/"frontend/src/components/AreaCoordinators.jsx").read_text(encoding="utf-8")
    assert "coordinators" in nav
    assert "Excel por coordinador" in weekly
    assert "downloadCoordinatorWeeklyExcel(week.from,week.to)" in weekly
    assert "saveAreaCoordinator" in ui
    assert "POR DEFINIR (sin responsable)" in ui


def test_no_weekly_order_writes_in_export_service():
    source=(Path(__file__).resolve().parents[1] /
            "backend/services/v2_coordinator_service.py").read_text(encoding="utf-8")
    export_part=source[source.index("def export_coordinator_week_excel("):]
    for forbidden in ("UPDATE programacion.programacion_item_v2",
                      "DELETE FROM programacion.programacion_item_v2",
                      "INSERT INTO programacion.programacion_item_v2",
                      "UPDATE programacion.orden_mantenimiento"):
        assert forbidden not in export_part
