from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text

from backend.database import get_engine
from backend.services.v2_programming_service import (
    V2ProgrammingError,
    _capacity,
    _monthly_demand,
    _validate_week,
    export_weekly_excel,
    export_weekly_pdf,
)



def _reconcile_weekly_pending(conn, date_from: date, specialty: str) -> dict[str, int]:
    """Concilia PMP+backlog inicial exclusivamente con cierres anteriores confirmados."""
    record = conn.execute(text("""
        WITH month_pmp AS (
          SELECT o.id
          FROM programacion.orden_mantenimiento o
          JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
          WHERE o.especialidad=:specialty
            AND o.periodo=date_trunc('month',CAST(:week_start AS date))::date
            AND NOT COALESCE(p.es_operacion,false)
                AND (
                  NOT EXISTS (
                    SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                    WHERE gs.periodo=date_trunc('month',CAST(:week_start AS date))::date
                      AND gs.numero_ot=upper(btrim(o.numero_ot))
                      AND gs.es_operacion=true
                  )
                )
        ),
        initial_backlog AS (
          SELECT o.id
          FROM programacion.backlog_v2 b
          JOIN programacion.orden_mantenimiento o ON o.id=b.orden_mantenimiento_id
          JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
          WHERE b.especialidad=:specialty
            AND NOT COALESCE(p.es_operacion,false)
                AND (
                  NOT EXISTS (
                    SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                    WHERE gs.periodo=date_trunc('month',CAST(:week_start AS date))::date
                      AND gs.numero_ot=upper(btrim(o.numero_ot))
                      AND gs.es_operacion=true
                  )
                )
            AND COALESCE(
              b.primera_semana_origen_inicio,b.semana_origen_inicio,o.periodo
            ) < date_trunc('month',CAST(:week_start AS date))::date
            AND (
              b.estado_seguimiento IN ('PENDIENTE_DISPONIBLE','PENDIENTE_PROGRAMADA')
              OR (
                b.estado_seguimiento='FINALIZADA'
                AND b.finalizado_en IS NOT NULL
                AND b.finalizado_en::date >= date_trunc('month',CAST(:week_start AS date))::date
              )
              OR (
                b.estado_seguimiento='ANULADA'
                AND COALESCE(b.ultimo_cierre_en,b.actualizado_en)::date
                    >= date_trunc('month',CAST(:week_start AS date))::date
              )
            )
        ),
        base_universe AS (
          SELECT id FROM month_pmp UNION SELECT id FROM initial_backlog
        ),
        prior_programmed AS (
          SELECT
            pi.orden_mantenimiento_id,
            bool_or(COALESCE(pi.finalizado,false)) AS completed,
            bool_or(COALESCE(pi.anulado,false)) AS annulled
          FROM programacion.programacion_item_v2 pi
          JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
          WHERE ps.especialidad=:specialty
            AND ps.estado='CERRADA'
            AND ps.semana_fin < :week_start
            AND ps.semana_fin >= date_trunc('month',CAST(:week_start AS date))::date
          GROUP BY pi.orden_mantenimiento_id
        ),
        prior_unplanned AS (
          SELECT DISTINCT
            COALESCE(snp.orden_mantenimiento_id,matched.id) AS order_id,
            upper(btrim(snp.numero_ot)) AS numero_ot
          FROM programacion.seguimiento_no_programado_v2 snp
          JOIN programacion.programacion_semanal_v2 ps ON ps.id=snp.programacion_id
          LEFT JOIN programacion.orden_mantenimiento matched
            ON snp.orden_mantenimiento_id IS NULL
           AND snp.numero_ot IS NOT NULL
           AND matched.numero_ot IS NOT NULL
           AND upper(btrim(matched.numero_ot))=upper(btrim(snp.numero_ot))
          WHERE ps.especialidad=:specialty
            AND ps.estado='CERRADA'
            AND ps.semana_fin < :week_start
            AND ps.semana_fin >= date_trunc('month',CAST(:week_start AS date))::date

          UNION

          -- Sheets FINALIZADA but not scheduled in any November week:
          -- register as resolved OUTSIDE programming, not as a completed
          -- job in a previously closed week. This is based on the latest
          -- month-state snapshot; do not invent a completion date.
          SELECT DISTINCT
            o.id AS order_id,
            upper(btrim(o.numero_ot)) AS numero_ot
          FROM programacion.google_sheet_ot_estado_v2 gs
          JOIN programacion.orden_mantenimiento o
            ON upper(btrim(o.numero_ot))=gs.numero_ot
           AND o.especialidad=:specialty
          JOIN programacion.activo a ON a.id=o.activo_id
          WHERE gs.periodo=date_trunc('month',CAST(:week_start AS date))::date
            AND gs.especialidad=:specialty
            AND gs.estado='FINALIZADA'
            AND gs.es_operacion=false
            AND upper(btrim(gs.activo_codigo))=upper(btrim(a.codigo))
            AND upper(btrim(gs.plan_trabajo))=upper(btrim(o.plan_clave_software))
            AND EXISTS (
              SELECT 1 FROM programacion.programacion_semanal_v2 prior_week
              WHERE prior_week.especialidad=:specialty
                AND prior_week.estado='CERRADA'
                AND prior_week.semana_fin<:week_start
                AND prior_week.semana_fin>=date_trunc('month',CAST(:week_start AS date))::date
            )
            AND NOT EXISTS (
              SELECT 1 FROM programacion.programacion_item_v2 scheduled_item
              JOIN programacion.programacion_semanal_v2 scheduled_week
                ON scheduled_week.id=scheduled_item.programacion_id
              JOIN programacion.orden_mantenimiento scheduled_order
                ON scheduled_order.id=scheduled_item.orden_mantenimiento_id
              WHERE scheduled_week.especialidad=:specialty
                AND scheduled_week.semana_inicio>=date_trunc('month',CAST(:week_start AS date))::date
                AND scheduled_week.semana_inicio<(date_trunc('month',CAST(:week_start AS date))::date + INTERVAL '1 month')
                AND upper(btrim(scheduled_order.numero_ot))=gs.numero_ot
            )
        ),
        flags AS (
          SELECT
            b.id,
            COALESCE(pp.completed,false) AS completed,
            COALESCE(pp.annulled,false) AS annulled,
            EXISTS (
              SELECT 1 FROM prior_unplanned pu WHERE pu.order_id=b.id
            ) AS outside_completed
          FROM base_universe b
          LEFT JOIN prior_programmed pp ON pp.orden_mantenimiento_id=b.id
        )
        SELECT
          (SELECT count(*) FROM base_universe)::int AS initial_count,
          count(*) FILTER (WHERE completed)::int AS finalized_programmed_count,
          count(*) FILTER (WHERE NOT completed AND annulled)::int AS annulled_count,
          count(*) FILTER (
            WHERE NOT completed AND NOT annulled AND outside_completed
          )::int AS finalized_unplanned_count,
          count(*) FILTER (
            WHERE NOT completed AND NOT annulled AND NOT outside_completed
          )::int AS remaining_count,
          (SELECT count(*) FROM prior_unplanned pu
            WHERE pu.order_id IS NULL
               OR NOT EXISTS (SELECT 1 FROM base_universe u WHERE u.id=pu.order_id)
          )::int AS external_executed_count
        FROM flags
    """), {"week_start": date_from, "specialty": specialty}).mappings().one()
    return {key: int(value or 0) for key, value in record.items()}


def get_week_programming(*, date_from: date, date_to: date, specialty: str) -> dict[str, Any]:
    specialty = _validate_week(date_from, date_to, specialty)
    with get_engine().connect() as conn:
        capacity = _capacity(conn, date_from, date_to, specialty)
        programming = conn.execute(text("""
            SELECT id,estado,hh_disponibles,hh_objetivo,hh_reserva,hh_objetivo_anterior,capacidad_modificada_en,
                   creado_en,actualizado_en,emitido_en,
                   cierre_en,cierre_por,cierre_archivo,cierre_total,cierre_finalizadas,cierre_pendientes,cierre_no_encontradas
            FROM programacion.programacion_semanal_v2
            WHERE semana_inicio=:date_from AND semana_fin=:date_to AND especialidad=:specialty
        """), {"date_from": date_from, "date_to": date_to, "specialty": specialty}).mappings().first()
        programming_id = int(programming["id"]) if programming else None

        # Todos los cortes reconstruyen la misma base historica.
        # Solo los cierres confirmados descuentan trabajo realizado/anulado;
        # un seguimiento provisional nunca reduce semanas posteriores.
        rows = [dict(r) for r in conn.execute(text("""
            WITH month_pmp AS (
              SELECT
                o.id AS orden_mantenimiento_id,
                true AS es_pmp_mes,
                false AS es_backlog_inicial
              FROM programacion.orden_mantenimiento o
              JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
              WHERE o.especialidad=:specialty
                AND o.periodo=date_trunc('month',CAST(:date_from AS date))::date
                AND NOT COALESCE(p.es_operacion,false)
                AND (
                  NOT EXISTS (
                    SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                    WHERE gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
                      AND gs.numero_ot=upper(btrim(o.numero_ot))
                      AND gs.es_operacion=true
                  )
                  OR EXISTS(
                    SELECT 1 FROM programacion.programacion_item_v2 held
                    WHERE held.orden_mantenimiento_id=o.id
                      AND held.programacion_id=CAST(:programming_id AS bigint)
                  )
                )
            ),
            initial_backlog AS (
              SELECT
                o.id AS orden_mantenimiento_id,
                false AS es_pmp_mes,
                true AS es_backlog_inicial
              FROM programacion.backlog_v2 b
              JOIN programacion.orden_mantenimiento o ON o.id=b.orden_mantenimiento_id
              JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
              WHERE b.especialidad=:specialty
                AND NOT COALESCE(p.es_operacion,false)
                AND (
                  NOT EXISTS (
                    SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                    WHERE gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
                      AND gs.numero_ot=upper(btrim(o.numero_ot))
                      AND gs.es_operacion=true
                  )
                  OR EXISTS(
                    SELECT 1 FROM programacion.programacion_item_v2 held
                    WHERE held.orden_mantenimiento_id=o.id
                      AND held.programacion_id=CAST(:programming_id AS bigint)
                  )
                )
                AND COALESCE(
                  b.primera_semana_origen_inicio,
                  b.semana_origen_inicio,
                  o.periodo
                ) < date_trunc('month',CAST(:date_from AS date))::date
                AND (
                  b.estado_seguimiento IN ('PENDIENTE_DISPONIBLE','PENDIENTE_PROGRAMADA')
                  OR (
                    b.estado_seguimiento='FINALIZADA'
                    AND b.finalizado_en IS NOT NULL
                    AND b.finalizado_en::date >= date_trunc('month',CAST(:date_from AS date))::date
                  )
                  OR (
                    b.estado_seguimiento='ANULADA'
                    AND COALESCE(b.ultimo_cierre_en,b.actualizado_en)::date >= date_trunc('month',CAST(:date_from AS date))::date
                  )
                )
            ),
            base_universe AS (
              SELECT
                orden_mantenimiento_id,
                bool_or(es_pmp_mes) AS es_pmp_mes,
                bool_or(es_backlog_inicial) AS es_backlog_inicial
              FROM (
                SELECT * FROM month_pmp
                UNION ALL
                SELECT * FROM initial_backlog
              ) u
              GROUP BY orden_mantenimiento_id
            ),
            resolved_before_week AS (
              SELECT DISTINCT pi.orden_mantenimiento_id
              FROM programacion.programacion_item_v2 pi
              JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
              WHERE ps.especialidad=:specialty
                AND ps.estado='CERRADA'
                AND ps.semana_fin < :date_from
                AND ps.semana_fin >= date_trunc('month',CAST(:date_from AS date))::date
                AND (
                  COALESCE(pi.finalizado,false)=true
                  OR COALESCE(pi.anulado,false)=true
                )

              UNION

              SELECT DISTINCT COALESCE(snp.orden_mantenimiento_id,o.id)
              FROM programacion.seguimiento_no_programado_v2 snp
              JOIN programacion.programacion_semanal_v2 ps ON ps.id=snp.programacion_id
              LEFT JOIN programacion.orden_mantenimiento o
                ON snp.orden_mantenimiento_id IS NULL
               AND snp.numero_ot IS NOT NULL
               AND o.numero_ot IS NOT NULL
               AND upper(btrim(o.numero_ot))=upper(btrim(snp.numero_ot))
              WHERE ps.especialidad=:specialty
                AND ps.estado='CERRADA'
                AND ps.semana_fin < :date_from
                AND ps.semana_fin >= date_trunc('month',CAST(:date_from AS date))::date
                AND COALESCE(snp.orden_mantenimiento_id,o.id) IS NOT NULL

              UNION

              -- Do not offer FINALIZADA OT from BASE DE DATOS again in week 2+.
              -- Existing current-week selections remain visible for review.
              SELECT DISTINCT o.id
              FROM programacion.google_sheet_ot_estado_v2 gs
              JOIN programacion.orden_mantenimiento o
                ON upper(btrim(o.numero_ot))=gs.numero_ot
               AND o.especialidad=:specialty
              JOIN programacion.activo a ON a.id=o.activo_id
              WHERE gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
                AND gs.especialidad=:specialty
                AND gs.estado='FINALIZADA'
                AND gs.es_operacion=false
                AND upper(btrim(gs.activo_codigo))=upper(btrim(a.codigo))
                AND upper(btrim(gs.plan_trabajo))=upper(btrim(o.plan_clave_software))
                AND EXISTS (
                  SELECT 1 FROM programacion.programacion_semanal_v2 prior_week
                  WHERE prior_week.especialidad=:specialty
                    AND prior_week.estado='CERRADA'
                    AND prior_week.semana_fin<:date_from
                    AND prior_week.semana_fin>=date_trunc('month',CAST(:date_from AS date))::date
                )
                AND NOT EXISTS (
                  SELECT 1 FROM programacion.programacion_item_v2 current_selection
                  WHERE current_selection.orden_mantenimiento_id=o.id
                    AND current_selection.programacion_id=CAST(:programming_id AS bigint)
                )
            ),
            moved_to_backlog_before_week AS (
              SELECT DISTINCT pi.orden_mantenimiento_id
              FROM programacion.programacion_item_v2 pi
              JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
              WHERE ps.especialidad=:specialty
                AND ps.estado='CERRADA'
                AND ps.semana_fin < :date_from
                AND ps.semana_fin >= date_trunc('month',CAST(:date_from AS date))::date
                AND COALESCE(pi.finalizado,false)=false
                AND COALESCE(pi.anulado,false)=false
            )
            SELECT
              o.id AS orden_mantenimiento_id,
              o.numero_ot,
              o.titulo,
              o.estado,
              o.especialidad,
              o.periodo,
              a.codigo AS activo_codigo,
              a.descripcion AS activo_descripcion,
              a.area_codigo,
              root.descripcion AS area_nombre,
              p.id AS plan_trabajo_id,
              -- Use the current month's Google source as the DISPLAY plan in
              -- weeks that are still open. Preserve the original master plan
              -- and never reinterpret already-closed historic programming.
              CASE WHEN CAST(:is_closed AS boolean)=false
                     AND gs_view.es_operacion=true
                     AND gs_view.especialidad=o.especialidad
                     AND upper(btrim(gs_view.activo_codigo))=upper(btrim(a.codigo))
                     AND NULLIF(btrim(gs_view.plan_trabajo),'') IS NOT NULL
                   THEN gs_view.plan_trabajo
                   ELSE p.plan_trabajo
              END AS plan_trabajo,
              p.plan_trabajo AS plan_trabajo_maestro,
              CASE WHEN CAST(:is_closed AS boolean)=false
                     AND gs_view.es_operacion=true
                     AND gs_view.especialidad=o.especialidad
                     AND upper(btrim(gs_view.activo_codigo))=upper(btrim(a.codigo))
                     AND NULLIF(btrim(gs_view.plan_trabajo),'') IS NOT NULL
                     AND upper(btrim(gs_view.plan_trabajo))<>upper(btrim(COALESCE(o.plan_clave_software,p.plan_trabajo)))
                   THEN true ELSE false END AS plan_diferente_fuente,
              p.descripcion_grupo,
              -- The saved original may differ from the authoritative Google
              -- source; show legacy saved rows without silently changing them.
              EXISTS (
                SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                WHERE gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
                  AND gs.numero_ot=upper(btrim(o.numero_ot))
                  AND gs.es_operacion=true
              ) OR EXISTS (
                SELECT 1 FROM programacion.operacion_exclusion_detalle_v2 ex
                WHERE ex.periodo=date_trunc('month',CAST(:date_from AS date))::date
                  AND upper(btrim(ex.numero_ot))=upper(btrim(o.numero_ot))
                  AND ex.motivo='OPERACION'
              ) AS excluida_operacion_fuente,
              p.numero_personas_efectivo,
              p.tiempo_parada_efectivo_min,
              p.requiere_parada,
              COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min) AS tiempo_min,
              round(
                COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min)/60.0
                * p.numero_personas_efectivo,
                2
              ) AS hh,
              b.id AS backlog_id,
              b.semana_origen_inicio,
              b.semana_origen_fin,
              b.movido_en,
              CASE WHEN current_item.id IS NOT NULL THEN true ELSE false END AS seleccionado,
              CASE
                WHEN current_item.id IS NOT NULL THEN COALESCE(current_item.origen_backlog,false)
                ELSE (
                  bu.es_backlog_inicial
                  OR moved.orden_mantenimiento_id IS NOT NULL
                )
              END AS es_backlog,
              CASE
                WHEN current_item.id IS NOT NULL THEN COALESCE(current_item.origen_backlog,false)
                ELSE (
                  bu.es_backlog_inicial
                  OR moved.orden_mantenimiento_id IS NOT NULL
                )
              END AS origen_backlog,
              CASE
                WHEN current_item.id IS NOT NULL THEN current_item.origen
                WHEN bu.es_backlog_inicial OR moved.orden_mantenimiento_id IS NOT NULL THEN 'BACKLOG'
                ELSE 'PMP_MES'
              END AS origen,
              current_item.estado_cierre,
              current_item.finalizado,
              current_item.verificado_en,
              -- Detectada como ejecutada en el seguimiento abierto, pero
              -- aun NO descontada por cierre (respetar el saldo historico).
              (
                current_item.id IS NULL
                AND EXISTS (
                  SELECT 1
                  FROM programacion.seguimiento_no_programado_v2 snp
                  JOIN programacion.programacion_semanal_v2 tracking_week
                    ON tracking_week.id=snp.programacion_id
                  WHERE tracking_week.especialidad=:specialty
                    AND tracking_week.estado<>'CERRADA'
                    AND tracking_week.semana_inicio<=:date_from
                    AND tracking_week.semana_inicio>=date_trunc('month',CAST(:date_from AS date))::date
                    AND upper(COALESCE(snp.estado_calendario,'')) LIKE 'FINALIZ%'
                    AND (
                      snp.orden_mantenimiento_id=o.id
                      OR (
                        snp.numero_ot IS NOT NULL
                        AND o.numero_ot IS NOT NULL
                        AND upper(btrim(snp.numero_ot))=upper(btrim(o.numero_ot))
                      )
                    )
                )
                OR (
                  current_item.id IS NULL
                  AND CAST(:is_closed AS boolean)=false
                  AND EXISTS (
                    SELECT 1
                    FROM programacion.finalizaciones_detectadas_v2 fd
                    JOIN programacion.programacion_semanal_v2 first_seen
                      ON first_seen.id=fd.programacion_origen_id
                    WHERE fd.orden_mantenimiento_id=o.id
                      AND fd.especialidad=:specialty
                      AND fd.periodo=date_trunc('month',CAST(:date_from AS date))::date
                      AND first_seen.semana_inicio<=:date_from
                  )
                )
              ) AS ejecutada_pendiente_cierre
            FROM base_universe bu
            JOIN programacion.orden_mantenimiento o ON o.id=bu.orden_mantenimiento_id
            JOIN programacion.activo a ON a.id=o.activo_id
            LEFT JOIN programacion.activo root ON root.codigo='BA-'||a.area_codigo
            JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
            LEFT JOIN programacion.google_sheet_ot_estado_v2 gs_view
              ON gs_view.periodo=date_trunc('month',CAST(:date_from AS date))::date
             AND gs_view.numero_ot=upper(btrim(o.numero_ot))
            LEFT JOIN programacion.backlog_v2 b
              ON b.orden_mantenimiento_id=o.id
             AND b.especialidad=:specialty
            LEFT JOIN moved_to_backlog_before_week moved
              ON moved.orden_mantenimiento_id=o.id
            LEFT JOIN programacion.programacion_item_v2 current_item
              ON current_item.orden_mantenimiento_id=o.id
             AND current_item.programacion_id=CAST(:programming_id AS bigint)
            WHERE NOT (
              CAST(:is_closed AS boolean)=false AND current_item.id IS NULL
              AND COALESCE(b.estado_seguimiento='FINALIZADA' AND b.finalizado_por='GOOGLE_SHEETS_CONCILIACION_BACKLOG',false)
            )
            AND NOT EXISTS (
              SELECT 1
              FROM resolved_before_week r
              WHERE r.orden_mantenimiento_id=o.id
            )
              AND (
                current_item.id IS NOT NULL
                OR (
                  p.numero_personas_efectivo IS NOT NULL
                  AND p.tiempo_parada_efectivo_min IS NOT NULL
                  AND p.requiere_parada IS NOT NULL
                  AND COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min) IS NOT NULL
                )
              )
            -- Proteger historico y reservas de semanas abiertas anteriores.
            AND NOT EXISTS (
              SELECT 1
              FROM programacion.programacion_item_v2 other_item
              JOIN programacion.programacion_semanal_v2 other_program
                ON other_program.id=other_item.programacion_id
              WHERE other_item.orden_mantenimiento_id=o.id
                AND other_program.especialidad=:specialty
                AND other_program.estado<>'CERRADA'
                AND other_program.semana_inicio<=:date_from
                AND (
                  CAST(:programming_id AS bigint) IS NULL
                  OR other_program.id<>CAST(:programming_id AS bigint)
                )
            )
            ORDER BY a.area_codigo,o.numero_ot NULLS LAST,a.codigo,p.plan_trabajo
        """), {
            "date_from": date_from,
            "specialty": specialty,
            "programming_id": programming_id,
            "is_closed": bool(programming and programming["estado"] == "CERRADA"),
        }).mappings()]
        selected_hh = round(sum(float(r["hh"] or 0) for r in rows if r["seleccionado"]), 2)
        monthly_demand = _monthly_demand(conn, date_from, specialty, programming_id)
        weekly_reconciliation = _reconcile_weekly_pending(conn, date_from, specialty)

    backlog = [r for r in rows if r["es_backlog"]]
    regular = [r for r in rows if not r["es_backlog"]]
    operating = [r for r in regular if r["requiere_parada"] is False]
    stopped = [r for r in regular if r["requiere_parada"] is True]
    return {
        "date_from": str(date_from), "date_to": str(date_to), "specialty": specialty,
        "capacity": capacity, "programming": dict(programming) if programming else None,
        "monthly_demand": monthly_demand,
        "weekly_reconciliation": weekly_reconciliation,
        "selected_hh": selected_hh,
        "selected_ids": [int(r["orden_mantenimiento_id"]) for r in rows if r["seleccionado"]],
        "operating": operating, "stopped": stopped, "backlog": backlog, "backlog_count": len(backlog),
    }


def save_week_programming(*, date_from: date, date_to: date, specialty: str, order_ids: list[int], created_by: str | None = None) -> dict[str, Any]:
    specialty = _validate_week(date_from, date_to, specialty)
    unique_ids = list(dict.fromkeys(int(x) for x in order_ids))
    if not unique_ids:
        raise V2ProgrammingError("Debes seleccionar al menos una orden/actividad")

    with get_engine().begin() as conn:
        capacity = _capacity(conn, date_from, date_to, specialty)
        if capacity["target"] <= 0:
            raise V2ProgrammingError("Esta especialidad no tiene H-H disponibles para la semana seleccionada")

        current = conn.execute(text("""
            SELECT id,estado FROM programacion.programacion_semanal_v2
            WHERE semana_inicio=:date_from AND semana_fin=:date_to AND especialidad=:specialty
            FOR UPDATE
        """), {"date_from": date_from, "date_to": date_to, "specialty": specialty}).mappings().first()
        current_id = int(current["id"]) if current else None
        if current and current["estado"] == "CERRADA":
            raise V2ProgrammingError("Esta semana ya fue cerrada. Las OT pendientes deben programarse desde BACKLOG en una semana nueva.")

        if current_id and conn.execute(text("""
            WITH events AS (
                SELECT -id AS id,NULL::bigint AS reversion_de
                FROM programacion.reprogramacion_semanal_auditoria_v2 WHERE programacion_id=:id
                UNION ALL
                SELECT id,reversion_de FROM programacion.reprogramacion_semanal_evento_v2 WHERE programacion_id=:id
            )
            SELECT EXISTS (SELECT 1 FROM events e WHERE e.reversion_de IS NULL
              AND NOT EXISTS (SELECT 1 FROM events r WHERE r.reversion_de=e.id))
        """), {"id": current_id}).scalar():
            raise V2ProgrammingError("Hay sustituciones activas. Reincorpora las OT desde Reprogramar semana antes de modificar el plan original.")

        # Mandatory revalidation at the moment of saving. The old plan's
        # es_operacion may be false even when the current Google source
        # explicitly classifies the very same OT as OPERACIÓN. Do not allow
        # a previously saved item to bypass this rule. Closed weeks above
        # are never edited.
        blocked_operations = conn.execute(text("""
            SELECT DISTINCT o.numero_ot
            FROM programacion.orden_mantenimiento o
            LEFT JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
            WHERE o.id=ANY(CAST(:ids AS bigint[]))
              AND (
                COALESCE(p.es_operacion,false)
                OR EXISTS (
                  SELECT 1 FROM programacion.google_sheet_ot_estado_v2 gs
                  WHERE gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
                    AND gs.numero_ot=upper(btrim(o.numero_ot))
                    AND gs.es_operacion=true
                )
                OR EXISTS (
                  SELECT 1 FROM programacion.operacion_exclusion_detalle_v2 ex
                  WHERE ex.periodo=date_trunc('month',CAST(:date_from AS date))::date
                    AND upper(btrim(ex.numero_ot))=upper(btrim(o.numero_ot))
                    AND ex.motivo='OPERACION'
                )
              )
            ORDER BY o.numero_ot LIMIT 10
        """), {"ids":unique_ids,"date_from":date_from}).scalars().all()
        if blocked_operations:
            examples=", ".join(str(ot) for ot in blocked_operations[:5])
            raise V2ProgrammingError(
                f"Las OT {examples} están clasificadas como OPERACIÓN en "
                "BASE DE DATOS o en exclusiones. Retíralas de la selección; "
                "no se alterarán cierres históricos ni H-H ya aprobadas."
            )

        # A completed OT in BASE DE DATOS must not be reprogrammed
        # after the first confirmed weekly close, even if nobody uploaded
        # a Lista de Calendario with "no programadas". Preserve current
        # selections until the user explicitly edits that week.
        finalized_source = conn.execute(text("""
            SELECT DISTINCT o.numero_ot
            FROM programacion.orden_mantenimiento o
            JOIN programacion.activo a ON a.id=o.activo_id
            JOIN programacion.google_sheet_ot_estado_v2 gs
              ON gs.numero_ot=upper(btrim(o.numero_ot))
            WHERE o.id=ANY(CAST(:ids AS bigint[]))
              AND o.especialidad=:specialty
              AND gs.periodo=date_trunc('month',CAST(:date_from AS date))::date
              AND gs.especialidad=:specialty
              AND gs.estado='FINALIZADA'
              AND gs.es_operacion=false
              AND upper(btrim(gs.activo_codigo))=upper(btrim(a.codigo))
              AND upper(btrim(gs.plan_trabajo))=upper(btrim(o.plan_clave_software))
              AND EXISTS (
                SELECT 1 FROM programacion.programacion_semanal_v2 prior_week
                WHERE prior_week.especialidad=:specialty
                  AND prior_week.estado='CERRADA'
                  AND prior_week.semana_fin<:date_from
                  AND prior_week.semana_fin>=date_trunc('month',CAST(:date_from AS date))::date
              )
              AND NOT EXISTS (
                SELECT 1 FROM programacion.programacion_item_v2 own
                WHERE own.programacion_id=CAST(:current_id AS bigint)
                  AND own.orden_mantenimiento_id=o.id
              )
            ORDER BY o.numero_ot LIMIT 10
        """), {
            "ids":unique_ids,"specialty":specialty,
            "date_from":date_from,"current_id":current_id,
        }).scalars().all()
        if finalized_source:
            raise V2ProgrammingError(
                f"La OT {finalized_source[0] or 'SIN ASIGNAR'} ya figura FINALIZADA "
                "en BASE DE DATOS. Se descuenta del pendiente de semanas siguientes "
                "y no debe programarse otra vez."
            )

        previous_ids: list[int] = []
        previous_origins: set[int] = set()
        if current_id:
            previous = conn.execute(text("""
                SELECT orden_mantenimiento_id,origen_backlog
                FROM programacion.programacion_item_v2 WHERE programacion_id=:id
            """), {"id": current_id}).mappings().all()
            previous_ids = [int(x["orden_mantenimiento_id"]) for x in previous]
            previous_origins = {int(x["orden_mantenimiento_id"]) for x in previous if x["origen_backlog"]}

        # El seguimiento provisional no confirma un cierre ni cambia el origen
        # backlog de una OT que sigue disponible para este corte.
        backlog_ids = {int(x) for x in conn.execute(text("""
            SELECT b.orden_mantenimiento_id
            FROM programacion.backlog_v2 b
            JOIN programacion.orden_mantenimiento o ON o.id=b.orden_mantenimiento_id
            WHERE b.orden_mantenimiento_id=ANY(CAST(:ids AS bigint[]))
              AND b.especialidad=:specialty
              AND COALESCE(
                b.primera_semana_origen_inicio,b.semana_origen_inicio,o.periodo
              )<:date_from
        """), {"ids": unique_ids, "specialty": specialty,
                "date_from": date_from}).scalars().all()}

        executed_outside = conn.execute(text("""
            SELECT DISTINCT o.numero_ot
            FROM programacion.orden_mantenimiento o
            WHERE o.id=ANY(CAST(:ids AS bigint[]))
              AND EXISTS (
                SELECT 1
                FROM programacion.seguimiento_no_programado_v2 snp
                JOIN programacion.programacion_semanal_v2 closed_week
                  ON closed_week.id=snp.programacion_id
                WHERE closed_week.especialidad=:specialty
                  AND closed_week.semana_inicio<=:date_from
                  AND closed_week.semana_inicio>=date_trunc('month',CAST(:date_from AS date))::date
                  AND upper(COALESCE(snp.estado_calendario,'')) LIKE 'FINALIZ%'
                  AND (
                    snp.orden_mantenimiento_id=o.id
                    OR (
                      snp.numero_ot IS NOT NULL
                      AND o.numero_ot IS NOT NULL
                      AND upper(btrim(snp.numero_ot))=upper(btrim(o.numero_ot))
                    )
                  )
              )
            LIMIT 10
        """), {"ids": unique_ids,"specialty": specialty,
                "date_from": date_from}).scalars().all()
        if executed_outside:
            first_ot = executed_outside[0] or "SIN ASIGNAR"
            raise V2ProgrammingError(
                f"La OT {first_ot} está registrada como FINALIZADA fuera de programación "
                "en un seguimiento anterior o actual. No se puede programar de nuevo; "
                "debe confirmarse el cierre correspondiente."
            )

        detected_in_month = conn.execute(text("""
            SELECT DISTINCT o.numero_ot
            FROM programacion.orden_mantenimiento o
            JOIN programacion.finalizaciones_detectadas_v2 fd
              ON fd.orden_mantenimiento_id=o.id
            JOIN programacion.programacion_semanal_v2 detected_week
              ON detected_week.id=fd.programacion_origen_id
            WHERE o.id=ANY(CAST(:ids AS bigint[]))
              AND fd.especialidad=:specialty
              AND fd.periodo=date_trunc('month',CAST(:date_from AS date))::date
              AND detected_week.semana_inicio<=:date_from
              AND NOT EXISTS (
                SELECT 1 FROM programacion.programacion_item_v2 own
                WHERE own.programacion_id=CAST(:current_id AS bigint)
                  AND own.orden_mantenimiento_id=o.id
              )
            LIMIT 10
        """), {"ids": unique_ids, "specialty": specialty,
                "date_from": date_from, "current_id": current_id}).scalars().all()
        if detected_in_month:
            raise V2ProgrammingError(
                f"La OT {detected_in_month[0] or 'SIN ASIGNAR'} ya fue detectada como "
                "FINALIZADA al actualizar el seguimiento del mes; no debe programarse otra vez."
            )

        rows = [dict(r) for r in conn.execute(text("""
            SELECT o.id AS orden_mantenimiento_id,o.numero_ot,p.requiere_parada,
              round(COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min)/60.0*p.numero_personas_efectivo,2) AS hh
            FROM programacion.orden_mantenimiento o
            JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
            WHERE o.id=ANY(CAST(:ids AS bigint[])) AND o.especialidad=:specialty
              AND NOT p.es_operacion
              AND NOT EXISTS (
                SELECT 1
                FROM programacion.programacion_item_v2 previous_item
                JOIN programacion.programacion_semanal_v2 closed_week
                  ON closed_week.id=previous_item.programacion_id
                WHERE previous_item.orden_mantenimiento_id=o.id
                  AND closed_week.especialidad=:specialty
                  AND closed_week.estado='CERRADA'
                  AND closed_week.semana_fin<:date_from
                  AND (COALESCE(previous_item.finalizado,false) OR COALESCE(previous_item.anulado,false))
              )
              AND p.numero_personas_efectivo IS NOT NULL AND p.tiempo_parada_efectivo_min IS NOT NULL
              AND p.requiere_parada IS NOT NULL AND COALESCE(o.tiempo_planeado_min,p.tiempo_ejecucion_min) IS NOT NULL
        """), {"ids": unique_ids, "specialty": specialty,
                 "date_from": date_from}).mappings()]
        if len(rows) != len(unique_ids):
            raise V2ProgrammingError("Una o más órdenes ya no están disponibles o tienen datos incompletos")

        conflicts = conn.execute(text("""
            SELECT o.numero_ot,ps.semana_inicio,ps.semana_fin,ps.especialidad
            FROM programacion.programacion_item_v2 pi
            JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
            JOIN programacion.orden_mantenimiento o ON o.id=pi.orden_mantenimiento_id
            WHERE pi.orden_mantenimiento_id=ANY(CAST(:ids AS bigint[]))
              AND ps.estado<>'CERRADA'
              AND (CAST(:current_id AS bigint) IS NULL OR ps.id<>CAST(:current_id AS bigint))
            LIMIT 10
        """), {"ids": unique_ids, "current_id": current_id}).mappings().all()
        if conflicts:
            first = conflicts[0]
            raise V2ProgrammingError(f"La OT {first['numero_ot'] or 'SIN ASIGNAR'} ya está programada del {first['semana_inicio']} al {first['semana_fin']}")

        total = round(sum(float(r["hh"] or 0) for r in rows), 2)
        if total > capacity["target"] + .001:
            raise V2ProgrammingError(f"La selección suma {total:.1f} H-H y supera la meta programable ({capacity['target']:.1f} H-H)")

        programming_id = conn.execute(text("""
            INSERT INTO programacion.programacion_semanal_v2(
              semana_inicio,semana_fin,especialidad,hh_disponibles,hh_objetivo,hh_reserva,estado,creado_por,actualizado_en
            ) VALUES(:date_from,:date_to,:specialty,:available,:target,:reserve,'GUARDADA',:created_by,now())
            ON CONFLICT(semana_inicio,semana_fin,especialidad)
            DO UPDATE SET hh_disponibles=EXCLUDED.hh_disponibles,hh_objetivo=EXCLUDED.hh_objetivo,
              hh_reserva=EXCLUDED.hh_reserva,estado='GUARDADA',
              hh_objetivo_anterior=NULL,capacidad_modificada_en=NULL,
              creado_por=COALESCE(EXCLUDED.creado_por,programacion.programacion_semanal_v2.creado_por),actualizado_en=now()
            RETURNING id
        """), {"date_from": date_from, "date_to": date_to, "specialty": specialty,
                 "available": capacity["available"], "target": capacity["target"], "reserve": capacity["reserve"], "created_by": created_by}).scalar_one()

        removed_ids = sorted(set(previous_ids) - set(unique_ids))
        if removed_ids:
            conn.execute(text("""
                INSERT INTO programacion.backlog_v2(
                  orden_mantenimiento_id,programacion_origen_id,semana_origen_inicio,semana_origen_fin,
                  especialidad,motivo,movido_por,movido_en,actualizado_en
                )
                SELECT x,:programming_id,:date_from,:date_to,:specialty,'RETIRADA DE PROGRAMACIÓN SEMANAL',:created_by,now(),now()
                FROM unnest(CAST(:removed_ids AS bigint[])) AS x
                ON CONFLICT(orden_mantenimiento_id)
                DO UPDATE SET estado_seguimiento='PENDIENTE_DISPONIBLE',ultima_programacion_id=NULL,
                  motivo=EXCLUDED.motivo,movido_por=EXCLUDED.movido_por,movido_en=now(),actualizado_en=now()
            """), {"programming_id": programming_id, "date_from": date_from, "date_to": date_to,
                     "specialty": specialty, "created_by": created_by, "removed_ids": removed_ids})

        if removed_ids:
            conn.execute(text("""
                UPDATE programacion.backlog_v2
                SET primera_semana_origen_inicio=COALESCE(primera_semana_origen_inicio,semana_origen_inicio),
                    primera_semana_origen_fin=COALESCE(primera_semana_origen_fin,semana_origen_fin)
                WHERE orden_mantenimiento_id=ANY(CAST(:ids AS bigint[]))
            """), {"ids": removed_ids})

        conn.execute(text("""
            UPDATE programacion.backlog_v2
            SET estado_seguimiento='PENDIENTE_PROGRAMADA',ultima_programacion_id=:programming_id,
                reprogramaciones=reprogramaciones+1,actualizado_en=now()
            WHERE orden_mantenimiento_id=ANY(CAST(:ids AS bigint[]))
              AND estado_seguimiento='PENDIENTE_DISPONIBLE'
        """), {"programming_id": programming_id, "ids": unique_ids})
        conn.execute(text("DELETE FROM programacion.programacion_item_v2 WHERE programacion_id=:programming_id"), {"programming_id": programming_id})
        for row in rows:
            order_id = int(row["orden_mantenimiento_id"])
            origin_backlog = order_id in backlog_ids or order_id in previous_origins
            origin = "BACKLOG" if origin_backlog else "PMP_MES"
            conn.execute(text("""
                INSERT INTO programacion.programacion_item_v2(
                  programacion_id,orden_mantenimiento_id,hh_programadas,requiere_parada,origen_backlog,origen
                ) VALUES(:programming_id,:order_id,:hh,:requires_stop,:origin_backlog,:origin)
            """), {"programming_id": programming_id, "order_id": order_id, "hh": row["hh"],
                     "requires_stop": row["requiere_parada"], "origin_backlog": origin_backlog, "origin": origin})

    return {
        "ok": True, "programming_id": int(programming_id), "hh_available": capacity["available"],
        "hh_target": capacity["target"], "hh_reserve": capacity["reserve"], "hh_programmed": total,
        "progress_pct": round(total / capacity["target"] * 100, 1) if capacity["target"] else 0,
        "items": len(rows), "moved_to_backlog": len(removed_ids),
    }
