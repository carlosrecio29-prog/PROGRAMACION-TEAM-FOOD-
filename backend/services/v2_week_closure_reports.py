"""Read-only reconciliation of confirmed weekly closure and saved substitution audit."""
from collections import Counter, defaultdict
from math import isfinite
import re
from textwrap import wrap
from sqlalchemy import text
from backend.database import get_engine
from backend.services.v2_closure_service import get_week_closure
from backend.services.v2_reprogramming_hours import enrich_events
from backend.services.v2_pdf_fallback import _PDF, _fmt, GREEN, MINT, AMBER, CREAM, BLUE, PALE, NAVY, GRAY, LINE, NAMES, SPECIALTY_FILENAMES

def key(value):
    return str(value or "").strip().upper()

def reconcile(report, events):
    original=[dict(r) for r in report["rows"] if r.get("estado_cierre")!="EXCLUIDA_OPERACION"]
    adjusted=[dict(r) for r in original]
    existing={key(r.get("numero_ot")) for r in original}
    reversed_ids={e["reversion_de"] for e in events if e.get("reversion_de") is not None}
    history=[]
    for c in events:
        if c.get("reversion_de") is not None:continue
        out=c.get("retirada") or {};inc=c.get("incorporada") or {}
        entry={**c,"resultado":"REVISAR","motivo_reincorporacion":""}
        if c["id"] in reversed_ids:
            entry["resultado"]="REINCORPORADA"
            entry["motivo_reincorporacion"]=next((e.get("motivo") or "" for e in events if e.get("reversion_de")==c["id"]),"")
        else:
            matches=[i for i,r in enumerate(adjusted) if r.get("programacion_item_id")==c["item_retirado_id"] and key(r.get("numero_ot"))==key(c["ot_retirada"])]
            incoming=key(c["ot_incorporada"])
            if len(matches)==1 and incoming and incoming not in existing and adjusted[matches[0]].get("finalizado") is False and not adjusted[matches[0]].get("anulado"):
                adjusted[matches[0]]={**inc,"numero_ot":incoming,"finalizado":True,"anulado":False,"estado_cierre":"FINALIZADA","hh_programadas":inc.get("hh_estimada"),"incorporada":True}
                existing.add(incoming)
                entry["resultado"]="APLICADA"
        history.append(entry)
    return original,adjusted,history

def metrics(rows):
    valid=[r for r in rows if not r.get("anulado")]
    done=[r for r in valid if r.get("finalizado") is True]
    pending=sum(r.get("finalizado") is False for r in valid)
    hh=done_hh=0.;missing=0
    for r in valid:
        try:
            v=float(r.get("hh_programadas"))
            if not isfinite(v) or v<0:raise ValueError()
        except (TypeError,ValueError):
            missing+=1;continue
        hh+=v
        if r.get("finalizado") is True:done_hh+=v
    return {"total":len(rows),"done":len(done),"pending":pending,"unknown":len(valid)-len(done)-pending,"annulled":len(rows)-len(valid),"ot":100*len(done)/len(valid) if valid else None,"hh":hh,"done_hh":done_hh,"missing":missing,"hh_pct":100*done_hh/hh if not missing and hh else None}

def pct(value):return "Sin dato" if value is None else _fmt(value,1)+"%"
def delta(a,b):return "Sin dato" if a is None or b is None else f"{b-a:+.1f}".replace(".",",")+" pp"
def clean(value):return " ".join(str(value or "").split())

def comment_summary(history):
    # Count repeated reasons by substitution, not by the number of comment fields.
    counts=Counter()
    ids={key(c.get(f)) for c in history for f in ("ot_retirada","ot_incorporada") if c.get(f)}
    for c in history:
        if c["resultado"]!="APLICADA":continue
        out=c.get("retirada") or {};inc=c.get("incorporada") or {}
        reasons=[out.get("comentario_general"),out.get("comentario_retiro"),inc.get("comentario_incorporacion")]
        if not any(reasons):reasons=[c.get("motivo")]
        sanitized=set()
        for raw in reasons:
            value=clean(raw)
            for ot in sorted(ids,key=len,reverse=True):
                if ot:value=re.sub(re.escape(ot),"[referencia]",value,flags=re.I)
            value=re.sub(r"\bOT[\s-]*\d+(?:[-/]\d+)*\b","[referencia]",value,flags=re.I)
            if value:sanitized.add(value)
        counts.update(sanitized)
    return counts.most_common()

def bar(pdf,label,value,color,x,y,width,note=""):
    pdf.text(x,y+15,label,9,NAVY,True)
    pdf.text(x+width-70,y+15,pct(value),10,color,True)
    pdf.rect(x,y,width,11,PALE)
    if value is not None:pdf.rect(x,y,width*max(0,min(100,value))/100,11,color)
    if note:pdf.text(x,y-12,note,8,GRAY)

def ot_base(m):
    return f"{m['done']} de {m['total']-m['annulled']} OT finalizadas / programadas elegibles"

def hh_base(m):
    label=f"{_fmt(m['done_hh'],2)} de {_fmt(m['hh'],2)} H-H finalizadas / programadas"
    return label+" (parcial)" if m["missing"] else label

def movement_tables(history, original):
    # Keep the two lists independent. Common comments are referenced in
    # each applicable row and printed in full once below both tables.
    notes={}
    removed=[]
    included=[]
    original_by_id={r.get("programacion_item_id"):r for r in original}
    for c in history:
        out={**original_by_id.get(c.get("item_retirado_id"),{}),**(c.get("retirada") or {})}
        inc=c.get("incorporada") or {}
        shared=clean(out.get("comentario_general") or inc.get("comentario_general"))
        out_comment=clean(out.get("comentario_retiro"))
        in_comment=clean(inc.get("comentario_incorporacion"))
        if not shared and not out_comment and not in_comment:
            shared=clean(c.get("motivo"))
        reference=""
        if shared:
            if shared not in notes:notes[shared]=f"CG-{len(notes)+1:02d}"
            reference="Ver "+notes[shared]
        def comment(individual):
            parts=[individual,reference]
            if c.get("motivo_reincorporacion"):
                parts.append("Reincorporación: "+clean(c["motivo_reincorporacion"]))
            return " | ".join(v for v in parts if v) or "Sin comentario individual"
        def description(row):
            return clean(row.get("plan_trabajo") or row.get("plan_clave_software") or row.get("descripcion_grupo")) or "Sin descripción registrada"
        def row_data(ot,row,hours,comment_text):
            return [ot,description(row),clean(row.get("activo_codigo")) or "Sin dato",
                    "Sin dato" if hours is None else _fmt(hours,2),comment_text,c["resultado"]]
        removed.append(row_data(c["ot_retirada"],out,out.get("hh_programadas"),comment(out_comment)))
        included.append(row_data(c["ot_incorporada"],inc,inc.get("hh_estimada"),comment(in_comment)))
    return removed,included,[(label,note) for note,label in notes.items()]

def wrapped_movement_table(pdf,title,rows,color,tint):
    # Local to these two tables: the standard PDF table clips long text.
    widths=[105,220,155,46,166,87]
    headings=["OT","PLAN DE TRABAJO / ACTIVIDAD","EQUIPO","H-H","COMENTARIO","ESTADO DEL CAMBIO"]
    def header():
        pdf.ensure(67)
        pdf.section(title)
        pdf.rect(31,pdf.y-24,779,24,color)
        x=31
        for label,width in zip(headings,widths):
            # Compact labels fit even the narrow status column.
            pdf.text(x+5,pdf.y-15,label,7.1,(1,1,1),True)
            x+=width
        pdf.y-=24
    header()
    if not rows:
        pdf.paragraph("No hay órdenes registradas.")
        return
    for i,row in enumerate(rows):
        # Conservative character widths avoid truncating plans and comments.
        lines=[wrap(clean(value),width=max(6,int((width-12)/4.9)),break_long_words=True,break_on_hyphens=False) or [""] for value,width in zip(row,widths)]
        total=max(map(len,lines));offset=0
        while offset<total:
            available=int((pdf.y-55-10)/11)
            if available<1 or (offset==0 and total<=30 and total>available):
                pdf.new_page();header()
                available=max(1,int((pdf.y-55-10)/11))
            n=min(available,total-offset)
            height=n*11+10
            pdf.rect(31,pdf.y-height,779,height,tint if i%2==0 else (1,1,1))
            x=31
            for cell,width in zip(lines,widths):
                for j,line in enumerate(cell[offset:offset+n]):
                    pdf.text(x+5,pdf.y-12-j*11,line,8,NAVY)
                x+=width
            pdf.rule(31,pdf.y-height,810,pdf.y-height,LINE)
            pdf.y-=height;offset+=n
    pdf.y-=15

def weekly_outside_total(programming):
    """Same weekly indicator as Seguimiento and the original closure PDF."""
    start=programming["semana_inicio"]
    if (start.year,start.month)>=(2026,11):
        from backend.services.v2_sheet_sync_service import weekly_finalized_outside_programming
        audit=weekly_finalized_outside_programming(
            year=start.year,month=start.month,specialty=programming["especialidad"],
            week_start=start,week_end=programming["semana_fin"])
        return int(audit["total"])
    from backend.services.v2_week_tracking_service import get_week_tracking
    tracking=get_week_tracking(programming["id"])
    return len((tracking.get("unplanned") or {}).get("rows") or [])

def render(report,events,version,*,outside_total=None):
    p=report["programming"];old,new,history=reconcile(report,events)
    a,b=metrics(old),metrics(new);sp=key(p["especialidad"])
    title="CIERRE SEMANAL - "+("RESUMEN EJECUTIVO" if version=="general" else "PROGRAMACIÓN AJUSTADA")+" - "+NAMES.get(sp,sp)
    pdf=_PDF(title,f"{p['semana_inicio']} AL {p['semana_fin']} | {NAMES.get(sp,sp)} | PLANTA BARRANQUILLA","SEMANAL")
    applied=sum(c["resultado"]=="APLICADA" for c in history)
    conflicts=sum(c["resultado"]=="REVISAR" for c in history)
    reversed_count=sum(c["resultado"]=="REINCORPORADA" for c in history)
    pdf.badge("CIERRE CONFIRMADO / CONCILIACIÓN DE REPROGRAMACIÓN",MINT,GREEN)
    cards=[("Cumplimiento original",pct(a["ot"]),"OT del cierre oficial",AMBER,CREAM),("Cumplimiento ajustado",pct(b["ot"]),"OT de la conciliación",GREEN,MINT),("Variación",delta(a["ot"],b["ot"]),"Puntos porcentuales",BLUE,PALE),("Sustituciones aplicadas",str(applied),"Retiros e incorporaciones",GREEN,MINT)]
    if version=="general":
        cards.append(("OT fuera de programación","Sin dato" if outside_total is None else _fmt(outside_total),"Finalizadas; plan original",BLUE,PALE))
    pdf.cards(cards,cols=len(cards))
    pdf.section("Comparativo de cumplimiento por OT y H-H")
    y=pdf.y-27
    bar(pdf,"OT ORIGINAL",a["ot"],AMBER,31,y,365,ot_base(a));bar(pdf,"OT AJUSTADA",b["ot"],GREEN,445,y,365,ot_base(b))
    bar(pdf,"H-H ORIGINAL",a["hh_pct"],AMBER,31,y-45,365,hh_base(a));bar(pdf,"H-H AJUSTADA",b["hh_pct"],GREEN,445,y-45,365,hh_base(b))
    pdf.y=y-69
    pdf.table(["INDICADOR","ORIGINAL","AJUSTADA","VARIACIÓN"],[
       ["OT programadas",a["total"],b["total"],b["total"]-a["total"]],["OT finalizadas",a["done"],b["done"],b["done"]-a["done"]],
       ["OT pendientes",a["pending"],b["pending"],b["pending"]-a["pending"]],["OT no verificadas",a["unknown"],b["unknown"],b["unknown"]-a["unknown"]],
       ["OT anuladas",a["annulled"],b["annulled"],b["annulled"]-a["annulled"]],
       ["H-H conocidas programadas",_fmt(a["hh"],2),_fmt(b["hh"],2),_fmt(b["hh"]-a["hh"],2)],
       ["H-H conocidas finalizadas",_fmt(a["done_hh"],2),_fmt(b["done_hh"],2),_fmt(b["done_hh"]-a["done_hh"],2)],
       ["Cumplimiento H-H",pct(a["hh_pct"]),pct(b["hh_pct"]),delta(a["hh_pct"],b["hh_pct"])],
       ["OT sin dato H-H",a["missing"],b["missing"],b["missing"]-a["missing"]]], [300,159,159,161],row_height=19)
    if version=="general":
        # Keep the methodology as a short footer note on the summary page,
        # rather than spilling paragraphs onto a page of their own.
        reconstructed=sum(bool(r.get("hh_reconstruida")) for r in new)
        note="Base OT: excluye OPERACIÓN y anuladas. H-H estimadas del PMP."
        if reconstructed:note+=f" Reconstruidas: {reconstructed} OT."
        if a["missing"] or b["missing"]:note+=" H-H sin dato: cálculo parcial."
        note+=" Ajuste no modifica el cierre oficial."
        pdf.text(31,43,note,7,GRAY)
    else:
        pdf.paragraph(f"Movimientos: {applied} aplicados, {reversed_count} reincorporados y {conflicts} en revisión. Se excluyen anulaciones y OPERACIÓN del porcentaje. Las H-H desconocidas no se estiman.")
        reconstructed=sum(bool(r.get("hh_reconstruida")) for r in new)
        if reconstructed:
            pdf.paragraph(f"H-H reconstruidas para {reconstructed} OT desde el PMP maestro vigente: minutos x personas / 60. No estaban guardadas al registrar la sustitución; no corresponden a horas reales medidas.",maxchars=115)
        pdf.paragraph("La vista ajustada concilia el cierre oficial con las incorporaciones confirmadas al guardar la sustitución. No modifica el cierre ni el Backlog. Una sustitución en conflicto no incrementa el cumplimiento.")
    if version=="general":
        pdf.new_page()
        pdf.section("Justificación de la reprogramación", "Únicamente órdenes involucradas en los cambios registrados.")
        removed,included,notes=movement_tables(history,old)
        wrapped_movement_table(pdf,"OT retiradas de la programación",removed,AMBER,CREAM)
        wrapped_movement_table(pdf,"OT incorporadas a la programación",included,GREEN,MINT)
        if notes:
            pdf.ensure(52)
            pdf.section("Comentarios generales", "Las referencias CG de cada tabla identifican el comentario común correspondiente.")
            for label,note in notes:
                pdf.paragraph(label+": "+note,maxchars=110)
                pdf.y-=5
    else:
        pdf.new_page()
        pdf.section("Cumplimiento por área")
        groups=defaultdict(lambda:[[],[]])
        for i,rows in enumerate((old,new)):
            for row in rows:groups[key(row.get("area_codigo")) or "SIN ÁREA"][i].append(row)
        for area,(aa,bb) in sorted(groups.items()):
            pdf.ensure(56);ma,mb=metrics(aa),metrics(bb);pdf.text(31,pdf.y,area,10,NAVY,True);pdf.y-=25
            bar(pdf,"Original",ma["ot"],AMBER,31,pdf.y,365);bar(pdf,"Ajustada",mb["ot"],GREEN,445,pdf.y,365);pdf.y-=26
        pdf.new_page();pdf.section("Órdenes retiradas e incorporadas", "Trazabilidad de todos los movimientos, con comentarios registrados íntegros.")
        if not history:pdf.paragraph("No hay sustituciones registradas.")
        for c in history:
            pdf.ensure(62);pdf.text(31,pdf.y,f"{c['ot_retirada']}  /  {c['ot_incorporada']}  |  {c['resultado']}",11,NAVY,True);pdf.y-=16
            o=c.get("retirada") or {};i=c.get("incorporada") or {}
            pdf.paragraph(f"Retiro: {o.get('area_codigo') or 'Sin área'} / {o.get('activo_codigo') or 'Sin equipo'} · Incorporación: {i.get('area_codigo') or 'Sin área'} / {i.get('activo_codigo') or 'Sin equipo'}",maxchars=110)
            pdf.paragraph("Comentario: "+(clean(c.get("motivo")) or "Sin comentario"),maxchars=110)
            if c.get("motivo_reincorporacion"):pdf.paragraph("Reincorporación: "+clean(c["motivo_reincorporacion"]),maxchars=110)
            pdf.paragraph("Registro: "+clean(c.get("registrado_en")),maxchars=110,size=8)
            pdf.y-=6;pdf.rule(31,pdf.y,810,pdf.y,LINE);pdf.y-=14
        pdf.new_page();pdf.section("Detalle de programación ajustada")
        lines=[]
        for row in new:
            state="ANULADA" if row.get("anulado") else "FINALIZADA" if row.get("finalizado") is True else "PENDIENTE" if row.get("finalizado") is False else "NO VERIFICADA"
            lines.append([row.get("numero_ot") or "SIN ASIGNAR",row.get("area_codigo") or "",row.get("activo_codigo") or "",row.get("plan_trabajo") or "",state,"Sin dato" if row.get("hh_programadas") is None else _fmt(row["hh_programadas"],2),"INCORPORADA" if row.get("incorporada") else "ORIGINAL"])
        pdf.table(["OT","ÁREA","EQUIPO","PLAN","ESTADO","H-H","ORIGEN"],lines,[125,70,115,230,100,60,79],repeat_title="Detalle ajustado")
    filename=f"informe_cierre_semanal_{SPECIALTY_FILENAMES.get(sp,sp.lower())}_{p['semana_inicio']}_al_{p['semana_fin']}_{p['id']}_{version}.pdf"
    return pdf.finish(),filename

def export_closed_week_version(year,month,programming_id,version):
    report=get_week_closure(programming_id)
    p=report["programming"]
    if p["estado"]!="CERRADA":raise ValueError("Confirma el cierre semanal antes de generar este informe.")
    if (p["semana_inicio"].year,p["semana_inicio"].month)!=(year,month):raise ValueError("La programación no corresponde al mes indicado.")
    with get_engine().connect() as conn:
        events=[dict(r) for r in conn.execute(text("""
          SELECT -id AS id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,motivo,registrado_en,NULL::bigint AS reversion_de
          FROM programacion.reprogramacion_semanal_auditoria_v2 WHERE programacion_id=:id
          UNION ALL
          SELECT id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,motivo,registrado_en,reversion_de
          FROM programacion.reprogramacion_semanal_evento_v2 WHERE programacion_id=:id ORDER BY registrado_en,id
        """),{"id":programming_id}).mappings()]
        events=enrich_events(conn,events,p["especialidad"])
    outside_total=weekly_outside_total(p) if version=="general" else None
    return render(report,events,version,outside_total=outside_total)
