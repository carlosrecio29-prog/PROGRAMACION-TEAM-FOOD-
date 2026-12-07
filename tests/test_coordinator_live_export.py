"""Diagnóstico temporal de endpoint productivo, sin editar datos."""
from io import BytesIO
from urllib.request import urlopen
from openpyxl import load_workbook

ROOT="https://programacion-team-food.vercel.app"


def _open(path):
    with urlopen(ROOT+path,timeout=60) as reply:
        payload=reply.read()
        status=reply.status
    print(path,status,len(payload),payload[:5])
    assert status==200
    assert payload[:2]==b"PK"
    return load_workbook(BytesIO(payload),read_only=False)


def test_coordinator_export_equals_individuals():
    indiv=[]
    for id in (70,71):
        wb=_open(f"/api/v2/programming/{id}/export.xlsx")
        indiv.append(wb.active.max_row-15)
        wb.close()
    workbook=_open("/api/v2/coordinator-programming/export.xlsx?"
                   "date_from=2026-12-03&date_to=2026-12-09")
    sheets=workbook.sheetnames
    print("hojas",sheets)
    assert sheets[0]=="RESUMEN"
    assert "POR DEFINIR" in sheets
    assert "BENJAMIN DE JESUS" in sheets
    assert "JULIO MEJIA" in sheets
    assert "JESID OLMOS" in sheets
    assert "ERIC TORRENEGRA" in sheets
    assert "JAVIER DIAZ" in sheets
    total=0
    for name in sheets[1:]:
        sh=workbook[name]
        assert sh["A15"].value=="OT"
        assert sh["M15"].value=="Especialidad"
        count=max(0,sh.max_row-15)
        print(name,count)
        total+=count
    print("SUMA",total,"Individual",indiv)
    assert total==sum(indiv)==125
    workbook.close()
