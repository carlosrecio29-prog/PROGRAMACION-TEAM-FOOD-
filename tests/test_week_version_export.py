from datetime import date
from io import BytesIO
from openpyxl import load_workbook
from backend.services.v2_week_version_export import general_workbook,detail_workbook,metrics

def sample():
    a={"numero_ot":"OT-SECRET-1","area_codigo":"ENV","finalizado":False,"hh_programadas":4,"requiere_parada":True}
    b={"numero_ot":"OT-SECRET-2","area_codigo":"ENV","finalizado":True,"hh_programadas":6}
    c={"numero_ot":"OT-SECRET-3","area_codigo":"SOP","finalizado":True,"hh_programadas":None,"ajuste":"INCORPORADA FUERA DE PROGRAMACIÓN"}
    return {"programming":{"id":1,"semana_inicio":date(2026,12,3),"semana_fin":date(2026,12,9),"especialidad":"MEC"},"original":[a,b],"ajustada":[c,b],"activos":[1],"conflictos":[],"revertidos":[],"cambios":[{"id":1,"ot_retirada":a["numero_ot"],"ot_incorporada":c["numero_ot"],"retirada":a,"incorporada":c,"motivo":"Falta de repuesto"}]}
def reload(wb):
    out=BytesIO();wb.save(out);return load_workbook(BytesIO(out.getvalue()))
def test_general_contains_aggregates_only_and_native_charts():
    wb=reload(general_workbook(sample()))
    assert wb.sheetnames==["Resumen ejecutivo","Comparación por área"]
    assert len(wb.worksheets[0]._charts)==2
    assert len(wb.worksheets[1]._charts)==1
    values=[str(c.value) for ws in wb for row in ws for c in row if c.value is not None]
    assert not any("OT-SECRET" in v or "Falta de repuesto" in v for v in values)
    assert "No calculable" not in values or metrics(sample()["ajustada"])["hh_pct"] is None
    assert metrics(sample()["original"])["ot"]==0.5
    assert metrics(sample()["ajustada"])["ot"]==1
    assert metrics(sample()["ajustada"])["hh_pct"] is None
def test_adjusted_details_include_audit_and_unknown_hours():
    wb=reload(detail_workbook(sample(),"ajustada",""))
    assert wb.sheetnames==["Ajustada","Retiros e incorporaciones"]
    assert wb["Ajustada"]["B8"].value=="OT-SECRET-3"
    assert wb["Ajustada"]["K8"].value=="SIN DATO"
    assert wb["Retiros e incorporaciones"]["H6"].value=="Falta de repuesto"
    assert wb["Retiros e incorporaciones"]["A6"].value=="OT-SECRET-1"
def test_original_preserves_order_list():
    wb=reload(detail_workbook(sample(),"original",""))
    assert wb.sheetnames==["Original"]
    assert wb["Original"]["B8"].value=="OT-SECRET-1"
