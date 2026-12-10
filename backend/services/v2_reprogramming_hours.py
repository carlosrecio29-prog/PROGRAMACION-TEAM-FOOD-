"""Read-only, exact identity matching of PMP hours for substituted OT."""
from math import isfinite
from sqlalchemy import text

def key(v):
    return str(v or "").strip().upper()

def known_hours(v):
    try:
        n=float(v)
        return n if isfinite(n) and n>=0 else None
    except (TypeError,ValueError,OverflowError):
        return None

def resolve_hours(row, masters, specialty):
    # Existing audited hours always take precedence, including a genuine zero.
    if known_hours(row.get("hh_estimada")) is not None:
        return dict(row)
    ot,asset,plan=(key(row.get(k)) for k in ("numero_ot","activo_codigo","plan_trabajo"))
    period=str(row.get("periodo_origen") or "")[:10]
    if not all((ot,asset,plan,period,key(specialty))):
        return dict(row)
    matches=[m for m in masters if key(m.get("numero_ot"))==ot and key(m.get("activo_codigo"))==asset
             and key(m.get("plan_clave_software"))==plan and key(m.get("especialidad"))==key(specialty)
             and str(m.get("periodo"))[:10]==period]
    if len(matches)!=1 or matches[0].get("es_operacion") is not False:
        return dict(row)
    m=matches[0];hh=known_hours(m.get("hh"))
    if hh is None:return dict(row)
    return {**row,"hh_estimada":hh,"hh_fuente":"PMP_MAESTRO","hh_minutos":float(m["minutos"]),"hh_personas":float(m["personas"])}

def enrich_hours(conn, rows, specialty):
    ots=list({key(r.get("numero_ot")) for r in rows if known_hours(r.get("hh_estimada")) is None and key(r.get("numero_ot"))})
    if not ots:return [dict(r) for r in rows]
    masters=[dict(m) for m in conn.execute(text("""
      SELECT o.numero_ot,o.periodo,o.especialidad,a.codigo AS activo_codigo,
             o.plan_clave_software,p.es_operacion,
             COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min) AS minutos,
             p.numero_personas_efectivo AS personas,
             CASE WHEN COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min)>=0
                       AND p.numero_personas_efectivo>0
                  THEN round(COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min)/60.0*p.numero_personas_efectivo,2) END AS hh
      FROM programacion.orden_mantenimiento o
      JOIN programacion.activo a ON a.id=o.activo_id
      JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
      WHERE upper(btrim(o.numero_ot))=ANY(CAST(:ots AS text[]))
        AND o.especialidad=:spec
    """),{"ots":ots,"spec":key(specialty)}).mappings()]
    return [resolve_hours(r,masters,specialty) for r in rows]

def enrich_events(conn, events, specialty):
    rows=[{**(c.get("incorporada") or {}),"numero_ot":c["ot_incorporada"]} for c in events]
    enriched=enrich_hours(conn,rows,specialty)
    return [{**c,"incorporada":({**row,"hh_reconstruida":True} if known_hours(old.get("hh_estimada")) is None and known_hours(row.get("hh_estimada")) is not None else row)}
            for c,old,row in zip(events,rows,enriched)]
