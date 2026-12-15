"""Reconcile available backlog using verified cross-period observations."""
import json
from sqlalchemy import text

ACTOR = "GOOGLE_SHEETS_CONCILIACION_BACKLOG"
RECONCILE_SQL = """
WITH historical_live AS (
  SELECT h.numero_ot,h.especialidad,h.activo_codigo,h.plan_trabajo,
         h.mes_fuente::date AS periodo, 'FINALIZADA'::text AS estado,
         false AS es_operacion, now() AS observado_en
  FROM jsonb_to_recordset(CAST(:historical AS jsonb))
       AS h(numero_ot text,especialidad text,activo_codigo text,plan_trabajo text,mes_fuente text)
  WHERE NOT EXISTS (
    SELECT 1 FROM programacion.google_sheet_ot_estado_v2 g
    WHERE g.numero_ot=h.numero_ot AND g.periodo>h.mes_fuente::date
      AND (g.estado<>'FINALIZADA' OR g.es_operacion
        OR g.especialidad<>h.especialidad
        OR upper(btrim(g.activo_codigo))<>upper(btrim(h.activo_codigo))
        OR upper(btrim(g.plan_trabajo))<>upper(btrim(h.plan_trabajo)))
  )
), evidence AS (
  SELECT numero_ot,especialidad,activo_codigo,plan_trabajo,periodo,
         estado,es_operacion,observado_en
  FROM programacion.google_sheet_ot_estado_v2
  UNION ALL SELECT numero_ot,especialidad,activo_codigo,plan_trabajo,periodo,
         estado,es_operacion,observado_en FROM historical_live
), candidates AS (
  SELECT b.id AS backlog_id,o.id AS order_id,o.numero_ot,
         gs.periodo AS fuente_periodo,gs.observado_en
  FROM programacion.backlog_v2 b
  JOIN programacion.orden_mantenimiento o ON o.id=b.orden_mantenimiento_id
  JOIN programacion.activo a ON a.id=o.activo_id
  JOIN programacion.plan_trabajo pt ON pt.id=o.plan_trabajo_id
  JOIN LATERAL (
    SELECT g.* FROM evidence g WHERE g.numero_ot=upper(btrim(o.numero_ot))
    ORDER BY g.observado_en DESC,g.periodo DESC LIMIT 1
  ) gs ON true
  WHERE b.estado_seguimiento='PENDIENTE_DISPONIBLE'
    AND NOT COALESCE(pt.es_operacion,false)
    AND gs.estado='FINALIZADA' AND NOT gs.es_operacion
    AND gs.especialidad=o.especialidad AND gs.especialidad=b.especialidad
    AND upper(btrim(gs.activo_codigo))=upper(btrim(a.codigo))
    AND upper(btrim(gs.plan_trabajo))=upper(btrim(o.plan_clave_software))
    AND gs.periodo>=o.periodo AND gs.periodo<=:period
    AND NOT (gs.numero_ot=ANY(CAST(:blocked AS text[])))
    AND NOT EXISTS (
      SELECT 1 FROM programacion.programacion_item_v2 pi
      JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
      WHERE pi.orden_mantenimiento_id=o.id AND ps.estado<>'CERRADA'
    )
    AND NOT EXISTS (
      SELECT 1 FROM evidence g WHERE g.numero_ot=gs.numero_ot
        AND g.observado_en=gs.observado_en
        AND (g.estado IS DISTINCT FROM gs.estado OR g.es_operacion IS DISTINCT FROM gs.es_operacion
          OR g.especialidad IS DISTINCT FROM gs.especialidad
          OR upper(btrim(g.activo_codigo)) IS DISTINCT FROM upper(btrim(gs.activo_codigo))
          OR upper(btrim(g.plan_trabajo)) IS DISTINCT FROM upper(btrim(gs.plan_trabajo)))
    )
    AND NOT EXISTS (
      SELECT 1 FROM programacion.backlog_v2 b2
      JOIN programacion.orden_mantenimiento o2 ON o2.id=b2.orden_mantenimiento_id
      WHERE b2.id<>b.id AND upper(btrim(o2.numero_ot))=gs.numero_ot
        AND b2.estado_seguimiento IN ('PENDIENTE_DISPONIBLE','PENDIENTE_PROGRAMADA')
    )
), changed AS (
  UPDATE programacion.backlog_v2 b SET estado_seguimiento='FINALIZADA',
    finalizado_por=:actor,finalizado_en=now(),actualizado_en=now()
  FROM candidates c WHERE b.id=c.backlog_id
    AND b.estado_seguimiento='PENDIENTE_DISPONIBLE'
  RETURNING c.*
), audit AS (
  INSERT INTO programacion.google_sheet_sync_cambio_v2(
    sincronizacion_id,periodo,numero_ot,orden_mantenimiento_id,
    accion,estado_anterior,estado_nuevo,detalle)
  SELECT :run,:period,numero_ot,order_id,'BACKLOG_FINALIZADO_ORIGEN',
    'PENDIENTE_DISPONIBLE','FINALIZADA',
    concat('Conciliación de backlog disponible; fuente ',fuente_periodo,
      '; evidencia observada ',observado_en,'; no acredita fecha real de ejecución ni modifica cierre.')
  FROM changed RETURNING id
)
SELECT count(*) FROM audit
"""

def reconcile_available_backlog(conn,run_id,period,historical,blocked=()):
    payload=[{**v,"mes_fuente":str(v["mes_fuente"])} for v in historical.values()]
    return int(conn.execute(text(RECONCILE_SQL),{
        "run":run_id,"period":period,"actor":ACTOR,
        "historical":json.dumps(payload,ensure_ascii=False),
        "blocked":list(blocked),
    }).scalar_one())
