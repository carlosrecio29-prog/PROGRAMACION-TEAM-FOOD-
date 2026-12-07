"""Asignación editable de áreas a coordinadores y programación semanal consolidada.

La exportación usa SOLO programacion_item_v2 guardada para el corte seleccionado;
nunca utiliza PMP pendiente ni altera tablas de órdenes, cierre o programación.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from io import BytesIO
import re
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from backend.database import get_engine
from backend.services.v2_programming_service import (
    V2ProgrammingError, _add_weekly_excel_sheet,
)


class CoordinatorError(ValueError):
    pass


def _coordinators(conn) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(text("""
        SELECT id, nombre FROM programacion.coordinador_v2
        WHERE activo=true ORDER BY nombre
    """)).mappings()]


def _areas(conn) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(text("""
        WITH areas AS (
            SELECT area_codigo, count(*)::int AS activos
            FROM programacion.activo
            WHERE area_codigo IS NOT NULL AND btrim(area_codigo)<>''
            GROUP BY area_codigo
        )
        SELECT a.area_codigo,
               COALESCE(NULLIF(btrim(root.descripcion),''),a.area_codigo) AS nombre_area,
               a.activos,c.id AS coordinador_id,c.nombre AS coordinador
        FROM areas a
        LEFT JOIN programacion.activo root
          ON root.codigo='BA-'||a.area_codigo
        LEFT JOIN programacion.area_coordinador_v2 ac
          ON ac.area_codigo=a.area_codigo
        LEFT JOIN programacion.coordinador_v2 c
          ON c.id=ac.coordinador_id AND c.activo=true
        ORDER BY nombre_area,a.area_codigo
    """)).mappings()]


def get_area_coordinator_config() -> dict[str, Any]:
    with get_engine().connect() as conn:
        areas = _areas(conn)
        coordinators = _coordinators(conn)
    return {
        "areas": areas,
        "coordinadores": coordinators,
        "sin_asignar": sum(1 for row in areas if not row["coordinador_id"]),
    }


def save_area_coordinator(area_code: str, coordinator_id: int | None) -> dict[str, Any]:
    area_code = str(area_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,40}",area_code):
        raise CoordinatorError("Código de área inválido.")
    with get_engine().begin() as conn:
        exists = conn.execute(text("""
            SELECT 1 FROM programacion.activo
            WHERE area_codigo=:code LIMIT 1
        """), {"code":area_code}).scalar()
        if not exists:
            raise CoordinatorError(f"El área {area_code} no existe en el maestro de equipos.")
        if coordinator_id is not None:
            coordinator = conn.execute(text("""
                SELECT id FROM programacion.coordinador_v2
                WHERE id=:id AND activo=true
            """), {"id":coordinator_id}).scalar()
            if not coordinator:
                raise CoordinatorError("El coordinador seleccionado no existe.")
        conn.execute(text("""
            INSERT INTO programacion.area_coordinador_v2(
                area_codigo,coordinador_id,actualizado_por)
            VALUES (:code,:coordinator_id,'ADMIN APP')
            ON CONFLICT (area_codigo) DO UPDATE SET
              coordinador_id=EXCLUDED.coordinador_id,
              actualizado_en=now(),actualizado_por='ADMIN APP'
        """), {"code":area_code,"coordinator_id":coordinator_id})
    return {"ok":True,"area_codigo":area_code,"coordinador_id":coordinator_id}


def create_coordinator(name: str) -> dict[str, Any]:
    name = " ".join(str(name or "").strip().upper().split())
    if not 2 <= len(name) <= 100 or any(ord(c)<32 for c in name):
        raise CoordinatorError("Escribe un nombre de coordinador válido (2 a 100 caracteres).")
    with get_engine().begin() as conn:
        row = conn.execute(text("""
            INSERT INTO programacion.coordinador_v2(nombre)
            VALUES (:name)
            ON CONFLICT (nombre) DO UPDATE SET activo=true
            RETURNING id,nombre
        """), {"name":name}).mappings().one()
    return {"ok":True, "coordinador":dict(row)}


def _week_items(conn, start: date, end: date) -> tuple[list[dict],list[dict]]:
    weeks = [dict(row) for row in conn.execute(text("""
        SELECT id,semana_inicio,semana_fin,especialidad,estado
        FROM programacion.programacion_semanal_v2
        WHERE semana_inicio=:start AND semana_fin=:end
          AND especialidad IN ('MEC','ELE','SER','MET')
        ORDER BY especialidad
    """),{"start":start,"end":end}).mappings()]
    if not weeks:
        raise CoordinatorError("No hay programación guardada para esta semana. Guarda una especialidad antes de exportar.")

    rows = [dict(row) for row in conn.execute(text("""
        SELECT pi.id AS programacion_item_id,ps.especialidad,
               o.id AS orden_mantenimiento_id,o.numero_ot,
               a.area_codigo,
               COALESCE(NULLIF(btrim(root.descripcion),''),a.area_codigo,'SIN ÁREA') AS area_nombre,
               a.codigo AS activo_codigo,a.descripcion AS activo_descripcion,
               a.criticidad,p.descripcion_grupo,p.plan_trabajo,
               p.numero_personas_efectivo AS personas,
               COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min) AS tiempo_min,
               pi.hh_programadas,pi.requiere_parada,pi.origen,
               CASE WHEN pi.requiere_parada THEN 'EQUIPO DETENIDO'
                    ELSE 'EQUIPO FUNCIONANDO' END AS condicion
        FROM programacion.programacion_item_v2 pi
        JOIN programacion.programacion_semanal_v2 ps
          ON ps.id=pi.programacion_id
        JOIN programacion.orden_mantenimiento o
          ON o.id=pi.orden_mantenimiento_id
        LEFT JOIN programacion.activo a ON a.id=o.activo_id
        LEFT JOIN programacion.activo root ON root.codigo='BA-'||a.area_codigo
        LEFT JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
        WHERE ps.semana_inicio=:start AND ps.semana_fin=:end
          AND ps.especialidad IN ('MEC','ELE','SER','MET')
        ORDER BY ps.especialidad,pi.requiere_parada,a.area_codigo,o.numero_ot
    """),{"start":start,"end":end}).mappings()]
    # Exactly one report entry per saved weekly programming item.
    if len(rows) != len({r["programacion_item_id"] for r in rows}):
        raise CoordinatorError("Se detectaron filas duplicadas en el origen semanal.")
    return weeks,rows


def _setup_summary(ws,groups: dict[str,list[dict]],start:date,end:date) -> None:
    ws.title = "RESUMEN"
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.tabColor="009B5A"
    ws.merge_cells("A1:I2")
    ws["A1"]="TEAM FOODS · PROGRAMACIÓN SEMANAL POR COORDINADOR"
    ws["A1"].font=Font(bold=True,size=16,color="007C49")
    ws["A1"].alignment=Alignment(vertical="center")
    ws["A3"]=f"Semana {start:%d/%m/%Y} al {end:%d/%m/%Y} · Todas las especialidades guardadas"
    ws["A3"].font=Font(size=10,color="17365D")
    headings=["COORDINADOR","ÁREAS","MEC","ELE","SER","MET","TOTAL OT","H-H PROGRAMADAS","H-H BACKLOG"]
    for col,label in enumerate(headings,1):
        c=ws.cell(5,col,label)
        c.fill=PatternFill("solid",fgColor="007C49")
        c.font=Font(color="FFFFFF",bold=True,size=9)
        c.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
    ws.row_dimensions[5].height=29
    total_count=0
    total_hh=0.0
    for index,(name,rows) in enumerate(groups.items(),6):
        areas=sorted({r["area_nombre"] or "SIN ÁREA" for r in rows})
        hh=sum(float(r["hh_programadas"] or 0) for r in rows)
        backlog=sum(float(r["hh_programadas"] or 0) for r in rows
                    if str(r.get("origen") or "").upper()=="BACKLOG")
        vals=[name,", ".join(areas),
              *[sum(1 for r in rows if r["especialidad"]==spec) for spec in ("MEC","ELE","SER","MET")],
              len(rows),round(hh,2),round(backlog,2)]
        for col,val in enumerate(vals,1):
            c=ws.cell(index,col,val)
            c.fill=PatternFill("solid",fgColor="EFF9F3" if index%2==0 else "FFFFFF")
            c.font=Font(size=9,color="173B31",bold=col in (1,7))
            c.alignment=Alignment(vertical="center",wrap_text=True)
        ws.row_dimensions[index].height=33 if len(areas)>2 else 24
        total_count+=len(rows)
        total_hh+=hh
    endrow=5+len(groups)
    ws.cell(endrow+2,1,"TOTAL GENERAL")
    ws.cell(endrow+2,7,total_count)
    ws.cell(endrow+2,8,round(total_hh,2))
    for col in (1,7,8):
        ws.cell(endrow+2,col).font=Font(bold=True,color="007C49")
    for col,width in enumerate([28,51,11,11,11,11,15,20,20],1):
        ws.column_dimensions[get_column_letter(col)].width=width
    ws.freeze_panes="A6"
    ws.auto_filter.ref=f"A5:I{endrow}"
    ws.print_area=f"A1:I{endrow+2}"
    ws.page_setup.orientation="landscape"


def export_coordinator_week_excel(start:date,end:date)->tuple[bytes,str]:
    if end<start or (end-start).days!=6:
        raise CoordinatorError("Selecciona una semana completa de 7 días.")
    with get_engine().connect() as conn:
        weeks,rows=_week_items(conn,start,end)
        areas=_areas(conn)
        names=[c["nombre"] for c in _coordinators(conn)]
    responsible={r["area_codigo"]:r["coordinador"] for r in areas}
    groups:dict[str,list[dict]]=defaultdict(list)
    # Incluye siempre las cinco hojas de coordinadores configurados,
    # incluso cuando aún no tengan órdenes de esa semana.
    for name in names:
        groups[name]=[]
    for row in rows:
        name=responsible.get(row.get("area_codigo")) or "POR DEFINIR"
        groups[name].append(row)
    # Si existen OT sin área, quedan visibles y sumadas en POR DEFINIR.
    if "POR DEFINIR" in groups and not groups["POR DEFINIR"]:
        del groups["POR DEFINIR"]
    groups=dict(sorted(groups.items(),key=lambda entry:
                       (entry[0]=="POR DEFINIR",entry[0])))
    if sum(len(g) for g in groups.values())!=len(rows):
        raise CoordinatorError("No coinciden las OT agrupadas con la programación guardada.")

    wb=Workbook()
    summary=wb.active
    _setup_summary(summary,groups,start,end)

    # El mismo generador utilizado por la exportación por especialidad.
    # Las capacidades de técnicos NO son repartibles por coordinador, por
    # lo cual se reemplazan los KPI de capacidad por conteos y H-H de OT.
    used={"RESUMEN"}
    for name,items in groups.items():
        title="POR DEFINIR" if name=="POR DEFINIR" else name[:31]
        base=title
        i=2
        while title in used:
            title=f"{base[:27]} {i}"
            i+=1
        used.add(title)
        header={
            "semana_inicio":start,"semana_fin":end,"especialidad":"TODAS",
            "estado":" / ".join(sorted({w["estado"] for w in weeks})),
            "hh_disponibles":0,"hh_objetivo":0,"hh_reserva":0,
            "hh_programadas":sum(float(x["hh_programadas"] or 0) for x in items),
            "items":len(items),"monthly_demand":{},
        }
        _add_weekly_excel_sheet(wb,header,items,
                               sheet_name=title,coordinator_name=name)
    out=BytesIO()
    wb.save(out)
    return out.getvalue(),f"programacion_por_coordinador_{start:%Y%m%d}_{end:%Y%m%d}.xlsx"
