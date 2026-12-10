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

def test_reports_have_comments_and_general_has_only_changed_orders():
    report,events=sample()
    general,name=render(report,events,"general")
    assert general.startswith(b"%PDF") and name.endswith("_general.pdf")
    assert b"Falta de repuesto" in general and b"OT-111-26" in general and b"OT-333-26" in general
    from backend.services.v2_pdf_fallback import _esc
    assert b"OT-222-26" not in general and _esc("CUMPLIMIENTO POR ÁREA") not in general
    adjusted,name=render(report,events,"ajustada")
    assert adjusted.startswith(b"%PDF") and name.endswith("_ajustada.pdf")
    assert b"OT-111-26" in adjusted and b"OT-333-26" in adjusted and b"Falta de repuesto" in adjusted

def test_reversal_does_not_inflate_closed_result():
    report,events=sample()
    events.append({**events[0],"id":2,"reversion_de":1,"motivo":"Disponible"})
    a,b,h=reconcile(report,events)
    assert metrics(a)==metrics(b) and h[0]["motivo_reincorporacion"]=="Disponible"


def test_exact_pmp_hours_and_general_report():
    from backend.services.v2_reprogramming_hours import resolve_hours
    row={"numero_ot":"OT-333-26","activo_codigo":"BA-X","plan_trabajo":"33-RUTINA","periodo_origen":"2026-12-01","hh_estimada":None}
    master={"numero_ot":"OT-333-26","activo_codigo":"BA-X","plan_clave_software":"33-RUTINA","periodo":date(2026,12,1),"especialidad":"MEC","es_operacion":False,"hh":2.5,"minutos":75,"personas":2}
    enriched=resolve_hours(row,[master],"MEC")
    assert enriched["hh_estimada"]==2.5
    assert resolve_hours(row,[master,master],"MEC")["hh_estimada"] is None
    assert resolve_hours(row,[{**master,"es_operacion":True}],"MEC")["hh_estimada"] is None
    assert resolve_hours(row,[master],"ELE")["hh_estimada"] is None
    assert resolve_hours({**row,"hh_estimada":1},[master],"MEC")["hh_estimada"]==1
    report,events=sample()
    events[0]["incorporada"]={**events[0]["incorporada"],**enriched,"hh_reconstruida":True}
    _,adjusted,_=reconcile(report,events)
    assert metrics(adjusted)["hh_pct"]==100
    assert metrics(adjusted)["hh"]==8.5
    pdf,_=render(report,events,"general")
    assert b"OT-111-26" in pdf and b"OT-222-26" not in pdf
    assert b"8,50" in pdf or b"8.50" in pdf

def test_comparison_bars_show_numerator_and_eligible_denominator():
    from backend.services.v2_week_closure_reports import ot_base,hh_base
    from backend.services.v2_pdf_fallback import _esc,_fmt
    report,events=sample()
    events[0]["incorporada"]["hh_estimada"]=2.5
    report["rows"].append({"numero_ot":"EXCLUDED","estado_cierre":"EXCLUIDA_OPERACION","hh_programadas":5})
    report["rows"].append({"numero_ot":"ANNULLED","anulado":True,"hh_programadas":8})
    old,new,_=reconcile(report,events)
    a,b=metrics(old),metrics(new)
    assert ot_base(a)=="1 de 2 OT finalizadas / programadas elegibles"
    assert ot_base(b)=="2 de 2 OT finalizadas / programadas elegibles"
    assert hh_base(a)==f"{_fmt(6,2)} de {_fmt(10,2)} H-H finalizadas / programadas"
    assert hh_base(b)==f"{_fmt(8.5,2)} de {_fmt(8.5,2)} H-H finalizadas / programadas"
    for version in ("general","ajustada"):
        pdf,_=render(report,events,version)
        for label in (ot_base(a),ot_base(b),hh_base(a),hh_base(b)):
            assert _esc(label) in pdf
    events[0]["incorporada"]["hh_estimada"]=None
    _,new,_=reconcile(report,events)
    assert hh_base(metrics(new)).endswith("(parcial)")

def test_general_separates_removed_and_incorporated_with_plans_and_comments():
    from backend.services.v2_week_closure_reports import movement_tables
    from backend.services.v2_pdf_fallback import _esc
    report,events=sample()
    report["rows"][0]["plan_trabajo"]="ANALISIS DE ACEITE"
    events[0]["retirada"]["comentario_general"]="Servicio pendiente de resultado"
    events[0]["incorporada"].update(plan_trabajo="RUTINA DE FILTROS",activo_codigo="BA-SI-01",hh_estimada=2.5)
    old,new,history=reconcile(report,events)
    out,inc,notes=movement_tables(history,old)
    assert out[0][0]=="OT-111-26" and inc[0][0]=="OT-333-26"
    assert out[0][1]=="ANALISIS DE ACEITE" and inc[0][1]=="RUTINA DE FILTROS"
    assert "Falta de repuesto" in out[0][4] and "Prioridad" in inc[0][4]
    assert "CG-01" in out[0][4] and "CG-01" in inc[0][4]
    assert notes==[("CG-01","Servicio pendiente de resultado")]
    pdf,_=render(report,events,"general")
    for value in ["OT RETIRADAS DE LA PROGRAMACIÓN","OT INCORPORADAS A LA PROGRAMACIÓN","ANALISIS DE ACEITE","RUTINA DE FILTROS","Servicio pendiente de resultado"]:
        assert _esc(value) in pdf
    assert b"OT-222-26" not in pdf

def test_general_summary_has_no_standalone_notes_page():
    import re
    from backend.services.v2_pdf_fallback import _esc
    report,events=sample()
    events[0]["incorporada"].update(hh_estimada=2.5,hh_reconstruida=True,plan_trabajo="RUTINA DE FILTROS")
    pdf,_=render(report,events,"general")
    assert len(re.findall(rb"/Type /Page\b",pdf))==2
    assert b"Reconstruidas: 1 OT." in pdf
    assert b"Movimientos: " not in pdf
    assert b"La vista ajustada concilia" not in pdf
    assert _esc("OT RETIRADAS DE LA PROGRAMACIÓN") in pdf
    assert _esc("OT INCORPORADAS A LA PROGRAMACIÓN") in pdf
    adjusted,_=render(report,events,"ajustada")
    assert b"Movimientos: " in adjusted

def test_general_outside_indicator_is_independent_of_substitutions(monkeypatch):
    from backend.services.v2_week_closure_reports import weekly_outside_total
    from backend.services import v2_sheet_sync_service
    from backend.services.v2_pdf_fallback import _esc
    report,events=sample()
    captured={}
    def audit(**kwargs):
        captured.update(kwargs)
        return {"total":163,"rows":[{"numero_ot":"OT-NEVER-LIST"}],"recortado":True}
    monkeypatch.setattr(v2_sheet_sync_service,"weekly_finalized_outside_programming",audit)
    total=weekly_outside_total(report["programming"])
    assert total==163 and captured["specialty"]=="MEC"
    assert captured["week_start"]==date(2026,12,3)
    assert captured["week_end"]==date(2026,12,9)
    pdf,_=render(report,events,"general",outside_total=total)
    assert _esc("OT FUERA DE PROGRAMACIÓN") in pdf
    assert b"(163) Tj" in pdf and b"OT-NEVER-LIST" not in pdf
    zero,_=render(report,events,"general",outside_total=0)
    assert _esc("OT FUERA DE PROGRAMACIÓN") in zero
    adjusted,_=render(report,events,"ajustada",outside_total=total)
    assert _esc("OT FUERA DE PROGRAMACIÓN") not in adjusted


def test_weekly_report_header_and_filename_identify_every_specialty():
    from backend.services.v2_pdf_fallback import NAMES,SPECIALTY_FILENAMES,_esc
    for code,label in NAMES.items():
        report,events=sample()
        report["programming"]["especialidad"]=code
        for version,title in (("general","RESUMEN EJECUTIVO"),("ajustada","PROGRAMACIÓN AJUSTADA")):
            raw,name=render(report,events,version,outside_total=0)
            import re
            pages=len(re.findall(rb"/Type /Page\b",raw))
            assert raw.count(_esc("CIERRE SEMANAL - "+title+" - "+label))==pages
            assert "_"+SPECIALTY_FILENAMES[code]+"_" in name
