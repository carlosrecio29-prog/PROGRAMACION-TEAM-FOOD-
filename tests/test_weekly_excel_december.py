"""Regresión: Excel semanal diciembre 2026 usa el mismo PMP que el PDF."""
from datetime import date
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from backend.services import v2_programming_service as svc


@pytest.mark.parametrize("specialty,count", [("MEC",47),("ELE",78)])
def test_week_one_december_xlsx_opens_without_errors(monkeypatch, specialty, count):
    header = {
        "semana_inicio": date(2026,12,3),
        "semana_fin": date(2026,12,9),
        "especialidad": specialty,
        "estado": "GUARDADA",
        "hh_disponibles": 384 if specialty=="MEC" else 285,
        "hh_objetivo": 245.76 if specialty=="MEC" else 182.4,
        "hh_reserva": 61.44 if specialty=="MEC" else 45.6,
        "hh_programadas": 120,
        "items": count,
        "monthly_demand": {
            "pmp_count": 400, "pmp_hh": 1000,
            "covered_count": count, "covered_hh": 120,
            "pending_count":400-count, "pending_hh": 880,
            "demand_before_week_hh": 1000,
            "suggested_week_hh": 182,
            "coverage_possible_pct": 18.2,
            "free_preventive_hh": 0,
        },
    }
    rows = [{
        "numero_ot": f"OT-{20000+i}-26",
        "area_nombre": "ENVASE",
        "area_codigo": "ENV",
        "criticidad": "A",
        "activo_codigo": f"BA-ENV-{i}",
        "activo_descripcion": "Motor dosificador",
        "plan_trabajo": "Inspección preventiva",
        "descripcion_grupo": "44",
        "personas": 2,
        "tiempo_min": 30,
        "hh_programadas": 1,
        "origen": "BACKLOG" if i%7==0 else "PMP",
        "requiere_parada": i%3==0,
    } for i in range(count)]
    monkeypatch.setattr(svc, "_report_data", lambda programming_id: (header, rows))
    data,filename = svc.export_weekly_excel(70 if specialty=="MEC" else 71)
    assert data[:2] == b"PK"
    assert filename == f"programacion_{specialty}_semana_1.xlsx"
    with ZipFile(BytesIO(data)) as archive:
        images = [name for name in archive.namelist() if name.startswith("xl/media/")]
        assert images, "El Excel debe conservar el logo corporativo"
        assert all(name.lower().endswith(".png") for name in images)
        assert all(not name.lower().endswith(".webp") for name in images)
    book = load_workbook(BytesIO(data),read_only=False)
    sheet = book.active
    assert sheet["A15"].value == "OT"
    assert sheet["A16"].value == "OT-20000-26"
    assert sheet.max_row == 15+count
    assert sheet["A10"].value
    book.close()


def test_empty_week_is_downloadable_excel(monkeypatch):
    header = {
        "semana_inicio": date(2026,12,3),
        "semana_fin": date(2026,12,9),
        "especialidad": "MEC", "estado":"GUARDADA",
        "hh_disponibles": 0, "hh_objetivo": 0,
        "hh_reserva": 0, "hh_programadas": 0, "items": 0,
        "monthly_demand": {},
    }
    monkeypatch.setattr(svc, "_report_data", lambda _: (header, []))
    data,name = svc.export_weekly_excel(70)
    assert name.endswith(".xlsx")
    book = load_workbook(BytesIO(data))
    assert book.active["A15"].value=="OT"
    book.close()
