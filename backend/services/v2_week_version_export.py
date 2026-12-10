"""Read-only exports for weekly tracking versions; no writes to schedules."""
from __future__ import annotations
from collections import defaultdict
from io import BytesIO
from math import isfinite
from pathlib import Path
import base64
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from backend.services.v2_week_tracking_service import export_week_tracking_excel, _week_number
from backend.services.v2_manual_tracking_service import get_week_tracking
from backend.services.v2_week_reprogramming_service import get_reprogramming

GREEN="009B5A"; DARK="16603D"; NAVY="17365D"; ORANGE="E58D30"; YELLOW="F4C20D"; GRAY="65766F"
LIGHT="EAF7EF"; PALE="FFF4D8"; LINE="D6E4DC"
SPECS={"MEC":"MECÁNICA","ELE":"ELÉCTRICA","SER":"SERVICIOS","MET":"METROLOGÍA"}

def key(v): return str(v or "").strip().upper()
def rate(n,d): return round(n/d, 3) if d else 0
def metrics(rows):
    valid=[r for r in rows if not r.get("anulado")]
    done=[r for r in valid if r.get("finalizado") is True]
    pending=[r for r in valid if r.get("finalizado") is False]
    def hours(rr):
        total=0.;missing=0
        for r in rr:
            v=r.get("hh_programadas")
            try:
                v=float(v)
                if not isfinite(v) or v<0: raise ValueError()
                total+=v
            except (ValueError,TypeError): missing+=1
        return round(total,2),missing
    hh,missing=hours(valid);done_hh,missing_done=hours(done)
    return dict(total=len(rows),done=len(done),pending=len(pending),unknown=len(valid)-len(done)-len(pending),annulled=len(rows)-len(valid),
        ot=rate(len(done),len(valid)),hh=hh,done_hh=done_hh,missing=missing,missing_done=missing_done,
        hh_pct=None if missing else rate(done_hh,hh))
def filtered(rows,area):
    return [r for r in rows if not area or key(r.get("area_codigo"))==area]
def text_cell(cell,value):
    cell.value=value
    if isinstance(value,str):cell.data_type="s"
def set_cell(ws,r,c,v,bold=False,fill=None,color=NAVY,size=10,fmt=None):
    cell=ws.cell(r,c);text_cell(cell,v);cell.font=Font(name="Calibri",size=size,bold=bold,color=color)
    cell.alignment=Alignment(vertical="center",wrap_text=True,horizontal="left" if isinstance(v,str) else "center")
    if fill:cell.fill=PatternFill("solid",fgColor=fill)
    if fmt:cell.number_format=fmt
    return cell
def merged(ws,rg,v,fill=None,color=NAVY,size=11,bold=True):
    ws.merge_cells(rg);cell=ws[rg.split(":")[0]];text_cell(cell,v)
    cell.font=Font(name="Calibri",size=size,bold=bold,color=color)
    cell.alignment=Alignment(vertical="center",horizontal="left",wrap_text=True,indent=1)
    if fill:
        for row in ws[rg]:
            for c in row:c.fill=PatternFill("solid",fgColor=fill)
    return cell
def base(ws,programming,title,scope):
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.orientation="landscape";ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=1
    ws.oddFooter.left.text="CEK GLOBAL · Inspection Services";ws.oddFooter.right.text="Página &P de &N"
    for c in range(1,13):ws.column_dimensions[get_column_letter(c)].width=13
    for row in (1,2,3):ws.row_dimensions[row].height=24
    try:
        from PIL import Image as PILImage
        png=BytesIO()
        with PILImage.open(BytesIO(base64.b64decode((Path(__file__).resolve().parents[1]/"assets"/"team_foods_logo.b64").read_text().strip()))) as source:
            source.convert("RGBA").save(png,format="PNG")
        png.seek(0)
        logo=Image(png)
        logo.width=142;logo.height=52;ws.add_image(logo,"A1")
    except Exception:merged(ws,"A1:B2","TEAM FOODS",color=GREEN)
    merged(ws,"C1:J2",title,color=DARK,size=19)
    merged(ws,"K1:L2","CEK GLOBAL",color=NAVY,size=13)
    sp=key(programming["especialidad"]);start=programming["semana_inicio"];end=programming["semana_fin"]
    merged(ws,"A3:L3",f"Planta Barranquilla · {SPECS.get(sp,sp)} · {start:%d/%m/%Y} al {end:%d/%m/%Y} · {scope}",fill="F0F5F2",size=11)
def card(ws,cols,label,value,fill,color):
    left,right=cols
    merged(ws,f"{left}5:{right}5",label,fill,color,10)
    merged(ws,f"{left}6:{right}7",value,fill,color,23)
def showpct(v):return "No calculable" if v is None else f"{v:.1%}"
def status(c,view):
    if c["id"] in set(view.get("revertidos",[])):return "REINCORPORADA"
    if c["id"] in set(view.get("conflictos",[])):return "REVISAR CONFLICTO"
    if c["id"] in set(view.get("activos",[])):return "RETIRADA"
    return "HISTÓRICA"
def change_rows(view):
    return [c for c in view.get("cambios",[]) if c.get("reversion_de") is None]
def chart(ws,title,cats,data,anchor,percent=False):
    obj=BarChart();obj.type="col";obj.grouping="clustered";obj.title=title;obj.height=8.3;obj.width=19
    obj.add_data(data,titles_from_data=True);obj.set_categories(cats);obj.legend.position="b"
    obj.y_axis.scaling.min=0
    if percent:obj.y_axis.scaling.max=1;obj.y_axis.numFmt="0%"
    obj.dLbls=DataLabelList();obj.dLbls.showVal=True
    if percent:obj.dLbls.numFmt="0.0%"
    for i,s in enumerate(obj.series):
        s.graphicalProperties.solidFill=[ORANGE,GREEN][i%2];s.graphicalProperties.line.noFill=True
    ws.add_chart(obj,anchor)
def general_workbook(view):
    p=view["programming"];old=metrics(view["original"]);new=metrics(view["ajustada"])
    applied=sum(r.get("ajuste")=="INCORPORADA FUERA DE PROGRAMACIÓN" for r in view["ajustada"])
    changes=change_rows(view)
    wb=Workbook();ws=wb.active;ws.title="Resumen ejecutivo";base(ws,p,"REPROGRAMACIÓN · RESUMEN EJECUTIVO","Todas las áreas")
    card(ws,("A","C"),"CUMPLIMIENTO ORIGINAL",showpct(old["ot"]),PALE,NAVY)
    card(ws,("D","F"),"CUMPLIMIENTO AJUSTADO",showpct(new["ot"]),LIGHT,DARK)
    card(ws,("G","I"),"VARIACIÓN DE CUMPLIMIENTO",f"{100*(new['ot']-old['ot']):+.1f} pp","EDF4FA",NAVY)
    card(ws,("J","L"),"SUSTITUCIONES APLICADAS",str(applied),LIGHT,DARK)
    ws.row_dimensions[5].height=22;ws.row_dimensions[6].height=23;ws.row_dimensions[7].height=23
    merged(ws,"A9:L9","COMPARACIÓN DE INDICADORES",fill=DARK,color="FFFFFF",size=12)
    headers=["Indicador","Original","Ajustada","Variación"]
    for c,v in enumerate(headers,1):set_cell(ws,10,c,v,True,"E6F0EA")
    rows=[("OT programadas",old["total"],new["total"]),("OT finalizadas",old["done"],new["done"]),("OT pendientes",old["pending"],new["pending"]),("OT sin validar",old["unknown"],new["unknown"]),("OT anuladas",old["annulled"],new["annulled"]),("Cumplimiento OT",old["ot"],new["ot"]),("H-H conocidas programadas",old["hh"],new["hh"]),("H-H conocidas finalizadas",old["done_hh"],new["done_hh"]),("Cumplimiento H-H",old["hh_pct"],new["hh_pct"]),("OT sin dato H-H",old["missing"],new["missing"])]
    ws.column_dimensions["A"].width=31;ws.column_dimensions["B"].width=16;ws.column_dimensions["C"].width=16;ws.column_dimensions["D"].width=16
    for i,(name,a,b) in enumerate(rows,11):
        fmt="0.0%" if "Cumplimiento" in name else "0.00" if "H-H conocidas" in name else "0"
        fill="F4F8F5" if i%2 else "FFFFFF"
        for col,value in enumerate([name,a if a is not None else "Sin dato",b if b is not None else "Sin dato",round((b-a)*100,1) if "Cumplimiento" in name and a is not None and b is not None else round(b-a,2) if a is not None and b is not None else "—"],1):
            set_cell(ws,i,col,value,col==1,fill,fmt=fmt if col in (2,3) and isinstance(value,(int,float)) else '0.0" pp"' if col==4 and "Cumplimiento" in name and isinstance(value,(int,float)) else None)
        ws.row_dimensions[i].height=22
    # Chart sources are aggregate metrics only. No OT IDs, plans or comments in this workbook.
    # Compact, contiguous sources for editable native Excel charts.
    for c,v in enumerate(["Indicador","Original","Ajustada"],1):set_cell(ws,24,c,v,True,"E6F0EA")
    set_cell(ws,25,1,"Cumplimiento OT");set_cell(ws,25,2,old["ot"],fmt="0.0%");set_cell(ws,25,3,new["ot"],fmt="0.0%")
    if old["hh_pct"] is not None and new["hh_pct"] is not None:
        set_cell(ws,26,1,"Cumplimiento H-H");set_cell(ws,26,2,old["hh_pct"],fmt="0.0%");set_cell(ws,26,3,new["hh_pct"],fmt="0.0%")
        end=26
    else:end=25
    chart(ws,"Cumplimiento · original vs ajustada",Reference(ws,min_col=1,min_row=25,max_row=end),Reference(ws,min_col=2,max_col=3,min_row=24,max_row=end),"F10",True)
    for c,v in enumerate(["Estado","Original","Ajustada"],1):set_cell(ws,28,c,v,True,"E6F0EA")
    for i,(label,k) in enumerate([("Finalizadas","done"),("Pendientes","pending"),("Sin validar","unknown")],29):
        for j,v in enumerate([label,old[k],new[k]],1):set_cell(ws,i,j,v)
    chart(ws,"Distribución de órdenes por estado",Reference(ws,min_col=1,min_row=29,max_row=31),Reference(ws,min_col=2,max_col=3,min_row=28,max_row=31),"F27")
    merged(ws,"A22:D23",f"Movimientos: {applied} retiros y {applied} incorporaciones aplicadas · {len(view.get('revertidos',[]))} revertidas · {len(view.get('conflictos',[]))} en revisión.",fill="EDF4FA",size=10)
    merged(ws,"A34:D38","H-H: los totales son horas conocidas; si falta una duración, no se informa un porcentaje completo. Los porcentajes excluyen anulaciones. El ajuste no reemplaza el cierre oficial.",fill=PALE,size=10,bold=False)
    ws.print_area="A1:O44"
    # Area breakdown, exclusively aggregate counts and percentages.
    ar=wb.create_sheet("Comparación por área");base(ar,p,"CUMPLIMIENTO POR ÁREA","Todas las áreas")
    groups=defaultdict(lambda:[[],[]])
    for idx,version in enumerate(("original","ajustada")):
        for row in view[version]:groups[key(row.get("area_codigo")) or "SIN ÁREA"][idx].append(row)
    labels=["Área","OT orig.","OT ajust.","Final. orig.","Final. ajust.","% OT orig.","% OT ajust.","Δ pp","% H-H orig.","% H-H ajust.","Sin H-H orig.","Sin H-H ajust."]
    for c,v in enumerate(labels,1):set_cell(ar,5,c,v,True,DARK,"FFFFFF")
    ar.row_dimensions[5].height=32
    for i,(area,(a,b)) in enumerate(sorted(groups.items()),6):
        m,n=metrics(a),metrics(b)
        vals=[area,m["total"],n["total"],m["done"],n["done"],m["ot"],n["ot"],round(100*(n["ot"]-m["ot"]),1),m["hh_pct"] if m["hh_pct"] is not None else "Sin dato",n["hh_pct"] if n["hh_pct"] is not None else "Sin dato",m["missing"],n["missing"]]
        for j,v in enumerate(vals,1):set_cell(ar,i,j,v,j==1,"F1F7F3" if i%2==0 else "FFFFFF",fmt="0.0%" if j in (6,7,9,10) and isinstance(v,(int,float)) else '0.0" pp"' if j==8 else None)
        ar.row_dimensions[i].height=23
    if groups:
        chart(ar,"Cumplimiento OT por área",Reference(ar,min_col=1,min_row=6,max_row=5+len(groups)),Reference(ar,min_col=6,max_col=7,min_row=5,max_row=5+len(groups)),f"A{8+len(groups)}",True)
    ar.freeze_panes="B6";ar.print_area=f"A1:L{25+len(groups)}"
    return wb
def detail_workbook(view,version,area):
    rows=filtered(view[version],area);p=view["programming"]
    content,_=export_week_tracking_excel(p["id"],area=area,version_data={"programming":p,"rows":rows},version_label=version.upper())
    wb=load_workbook(BytesIO(content));ws=wb.active;ws.title=version.capitalize()
    # Correct H-H summary from the selected rows, without altering table layout.
    m=metrics(rows)
    ws["A6"]=f"H-H conocidas: {m['done_hh']:.2f} / {m['hh']:.2f} · Cumplimiento H-H: {showpct(m['hh_pct'])} · OT sin H-H: {m['missing']} · No sustituye cierre oficial."
    ws.row_dimensions[6].height=25;ws["A6"].alignment=Alignment(wrap_text=True,vertical="center")
    if version=="ajustada":
        audit=wb.create_sheet("Retiros e incorporaciones");base(audit,p,"TRAZABILIDAD DE SUSTITUCIONES",f"Área {area}" if area else "Todas las áreas")
        headings=["OT retirada","Área retirada","Equipo retirado","Cuadro de origen","OT incorporada","Área incorporada","Equipo incorporado","Comentario registrado","Fecha","Estado","Motivo reincorporación"]
        for i,v in enumerate(headings,1):set_cell(audit,5,i,v,True,DARK,"FFFFFF")
        audit.row_dimensions[5].height=30
        for idx,w in enumerate([18,16,23,21,18,16,23,55,25,23,50],1):audit.column_dimensions[get_column_letter(idx)].width=w
        selected=[c for c in change_rows(view) if not area or area in (key(c.get("retirada",{}).get("area_codigo")),key(c.get("incorporada",{}).get("area_codigo")))]
        for i,c in enumerate(selected,6):
            o=c.get("retirada") or {};n=c.get("incorporada") or {}
            origin="Backlog" if o.get("origen_backlog") or o.get("origen")=="BACKLOG" else "Equipo detenido" if o.get("requiere_parada") is True else "Equipo operando" if o.get("requiere_parada") is False else "Sin dato"
            reverse=next((e for e in view.get("cambios",[]) if e.get("reversion_de")==c["id"]),{})
            vals=[c["ot_retirada"],o.get("area_codigo"),o.get("activo_codigo"),origin,c["ot_incorporada"],n.get("area_codigo"),n.get("activo_codigo"),c.get("motivo"),str(c.get("registrado_en") or ""),status(c,view),reverse.get("motivo")]
            for j,v in enumerate(vals,1):set_cell(audit,i,j,v or "",j in (1,5),"F1F7F3" if i%2==0 else "FFFFFF")
            audit.row_dimensions[i].height=max(32, min(180, 15*(1+max(len(str(vals[7] or "")),len(str(vals[10] or "")))//48)))
        if not selected:merged(audit,"A6:K6","No hay sustituciones registradas para el alcance seleccionado.")
        audit.freeze_panes="A6";audit.auto_filter.ref=f"A5:K{max(5,5+len(selected))}";audit.print_area=f"A1:K{max(6,5+len(selected))}"
        audit.page_setup.fitToHeight=0;audit.print_title_rows="1:5"
    return wb
def export_week_version(programming_id,version,area=None):
    area=key(area)
    if version=="original":
        data=get_week_tracking(programming_id)
        view={"programming":data["programming"],"original":data["rows"]}
    else:view=get_reprogramming(programming_id)
    wb=general_workbook(view) if version=="general" else detail_workbook(view,version,area)
    p=view["programming"];start=p["semana_inicio"];week=_week_number(start)
    scope=f"_{area}" if area and version!="general" else ""
    filename=f"seguimiento_{key(p['especialidad'])}_{start:%Y%m%d}_semana_{week or 'transicion'}_{version}{scope}.xlsx"
    output=BytesIO();wb.save(output);return output.getvalue(),filename
