from datetime import date
from backend.services.v2_week_closure_reports import reconcile,metrics,render,comment_summary

def sample():
    a={"programacion_item_id":1,"numero_ot":"OT-111-26","area_codigo":"ENV","finalizado":False,"hh_programadas":4,"estado_cierre":"PENDIENTE"}
    b={"programacion_item_id":2,"numero_ot":"OT-222-26","area_codigo":"ENV","finalizado":True,"hh_programadas":6,"estado_cierre":"FINALIZADA"}
    c={"numero_ot":"OT-333-26","area_codigo":"SOP","hh_estimada":None,"comentario_incorporacion":"Prioridad"}
    report={"programming":{"id":1,"especialidad":"MEC","semana_inicio":date(2026,12,3),"semana_fin":date(2026,12,9),"estado":"CERRADA"},"rows":[a,b]}
    events=[{"id":1,"item_retirado_id":1,"ot_retirada":a["numero_ot"],"ot_incorporada":c["numero_ot"],"retirada":{**a,"comentario_retiro":"Falta de repuesto OT-111-26"},"incorporada":c,"motivo":"Retiro: Falta de repuesto OT-111-26 | Incorporación: Prioridad"}]
    return report,events

def test_closure_comparison_and_no_invented_hours():
    report,events=sample();a,b,h=reconcile(report,events)
    assert metrics(a)["ot"]==50 and metrics(b)["ot"]==100
    assert metrics(b)["hh_pct"] is None and h[0]["resultado"]=="APLICADA"
    assert not any("OT-111-26" in v for v,n in comment_summary(h))
    report["rows"][0]["finalizado"]=True
    assert reconcile(report,events)[2][0]["resultado"]=="REVISAR"

def test_reports_have_comments_and_general_has_no_order_numbers():
    report,events=sample()
    general,name=render(report,events,"general")
    assert general.startswith(b"%PDF") and name.endswith("_general.pdf")
    assert b"Falta de repuesto" in general and b"OT-111-26" not in general and b"OT-333-26" not in general
    adjusted,name=render(report,events,"ajustada")
    assert adjusted.startswith(b"%PDF") and name.endswith("_ajustada.pdf")
    assert b"OT-111-26" in adjusted and b"OT-333-26" in adjusted and b"Falta de repuesto" in adjusted

def test_reversal_does_not_inflate_closed_result():
    report,events=sample()
    events.append({**events[0],"id":2,"reversion_de":1,"motivo":"Disponible"})
    a,b,h=reconcile(report,events)
    assert metrics(a)==metrics(b) and h[0]["motivo_reincorporacion"]=="Disponible"
