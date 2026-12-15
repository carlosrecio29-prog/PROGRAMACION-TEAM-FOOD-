from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from backend.database import get_engine

SPREADSHEET_ID = "1Or0L7epumDQUsUuLjb4FXt-7FRbC16pJ8-b0VwROwdo"
SPECIALTIES = {"ELE", "MEC", "MET", "SER"}
MONTHS = {name: i for i, name in enumerate(
    ("ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO",
     "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"), 1
)}
REQUIRED_HEADERS = (
    "MES", "# DE ORDEN", "ESPECIALIDAD", "CODIGO",
    "ESTADO", "PLAN DE TRABAJO"
)


class SheetSyncError(Exception):
    pass


def _norm(value: Any) -> str:
    string = unicodedata.normalize("NFD", str(value or ""))
    return re.sub(r"\s+", " ", "".join(ch for ch in string if not unicodedata.combining(ch))).strip().upper()


def _status(value: Any) -> str | None:
    raw = _norm(value)
    if raw.startswith("FINALIZ"): return "FINALIZADA"
    if raw.startswith("ANUL"): return "ANULADA"
    if raw.startswith(("PEND", "ABIER", "PROGRAM", "EN PROCESO")): return "PENDIENTE"
    return None


def _operation(plan: Any) -> bool:
    name = re.sub(r"^\d+\s*[-–—:._/|]+\s*", "", _norm(plan))
    return bool(re.match(r"^OPERACION(?:\b|\s|[-–—:._/|])", name))


def _minutes(value: Any) -> Decimal | None:
    if value is None or not str(value).strip(): return None
    try:
        result = Decimal(str(value).strip().replace(" ", "").replace(",", "."))
        return result if result.is_finite() and result >= 0 else None
    except (ValueError, InvalidOperation):
        return None


def _chunks(items: list[dict[str, Any]], size: int):
    """Bound SQL JSONB batches; keep all statements in the same transaction."""
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _missing_source_plan(value: Any) -> bool:
    normalized = _norm(value)
    return not normalized or normalized in {"NO ENCONTRADO", "#N/A", "#N/D", "#REF!", "#ERROR!", "#VALUE!", "#VALOR!", "#NAME?", "#NOMBRE?", "#NUM!", "#DIV/0!", "#NULL!", "#NULO!", "CARGANDO...", "LOADING..."}


def _parse_rows(values: list[list[Any]], period: date,
                prior_plans: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, int]]:
    if not values: raise SheetSyncError("BASE DE DATOS no contiene encabezados.")
    head = {_norm(name): idx for idx, name in enumerate(values[0])}
    missing = [name for name in REQUIRED_HEADERS if name not in head]
    if missing: raise SheetSyncError("BASE DE DATOS no contiene las columnas requeridas: " + ", ".join(missing))

    def cell(row: list[Any], name: str) -> Any:
        index = head.get(name)
        return row[index] if index is not None and index < len(row) else None

    selected: dict[str, dict[str, Any]] = {}
    conflicts: set[str] = set()
    errors: list[str] = []
    stats: Counter[str] = Counter()
    for row_number, row in enumerate(values[1:], 2):
        if MONTHS.get(_norm(cell(row, "MES"))) != period.month:
            continue
        ot = _norm(cell(row, "# DE ORDEN"))
        if not ot:
            continue
        spec = _norm(cell(row, "ESPECIALIDAD"))
        if spec not in SPECIALTIES:
            continue
        stats["filas_periodo"] += 1
        source_status = _status(cell(row, "ESTADO"))
        plan = str(cell(row, "PLAN DE TRABAJO") or "").strip()
        asset = str(cell(row, "CODIGO") or "").strip()
        if not re.fullmatch(r"OT-[\d]+-[\d]{2,4}", ot):
            errors.append(f"Fila {row_number}: número de OT inválido")
            continue
        if not source_status or not asset:
            errors.append(f"{ot}: estado o equipo incompleto (fila {row_number})")
            continue
        recovered = False
        if _missing_source_plan(plan):
            stats["filas_sin_plan"] += 1
            prior = (prior_plans or {}).get(ot)
            # Never infer a plan for new OT or a different asset/specialty.
            # Only reuse a trusted, exact, same-period source observation.
            if (prior and _norm(prior["especialidad"]) == spec
                    and _norm(prior["activo_codigo"]) == _norm(asset)
                    and not _missing_source_plan(prior["plan_trabajo"])
                    and bool(prior["es_operacion"]) == _operation(prior["plan_trabajo"])):
                plan = prior["plan_trabajo"]
                recovered = True
            else:
                errors.append(f"{ot}: plan de origen no disponible; sin coincidencia segura (fila {row_number})")
                continue
        raw_year = str(cell(row, "ANO") or "").strip()
        if raw_year and raw_year.isdigit():
            source_year = int(raw_year)
        else:
            suffix = ot.rsplit("-", 1)[-1]
            source_year = 2000 + int(suffix) if len(suffix) == 2 else int(suffix)
        original_row = cell(row, "__ORIGINAL_ROW")
        if str(original_row or "").isdigit():
            row_number = int(original_row)
        item = {
            "ot": ot, "spec": spec, "asset": asset, "plan": plan,
            "title": str(cell(row, "OBSERVACION") or cell(row, "DESCRIPCION") or "").strip(),
            "asset_description": str(cell(row, "DESCRIPCION") or "").strip(),
            "criticidad": _norm(cell(row, "CRITICIDAD"))[:1],
            "estado": source_status, "source_year": source_year,
            "minutes": _minutes(cell(row, "TIEMPO")),
            "operation": _operation(plan), "row": row_number,
            "plan_recuperado": recovered,
        }
        previous = selected.get(ot)
        if previous:
            stats["filas_repetidas"] += 1
            if any(previous[field] != item[field] for field in ("spec", "asset", "plan", "estado")):
                conflicts.add(ot)
        else:
            selected[ot] = item
    for ot in conflicts:
        selected.pop(ot, None)
        errors.append(f"{ot}: filas con datos contradictorios; no se actualizará automáticamente")
    stats["planes_recuperados"] = sum(bool(item.get("plan_recuperado")) for item in selected.values())
    stats["ots_unicas_validas"] = len(selected)
    stats["duplicados_conflictivos"] = len(conflicts)
    if not stats["filas_periodo"]:
        raise SheetSyncError(f"No hay OT de {period.month:02d}/{period.year} en BASE DE DATOS; sincronización cancelada.")
    return selected, errors, dict(stats)


def _read_sheet_apps_script(year: int, month: int) -> list[list[Any]]:
    # La lectura utiliza exclusivamente Apps Script; no altera ninguna OT.
    # Las credenciales viajan en el cuerpo POST HTTPS, nunca al navegador.
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    url = os.environ.get("APPS_SCRIPT_WEBAPP_URL", "").strip()
    secret = os.environ.get("SHEET_SYNC_SECRET", "").strip()
    if not url or len(secret) < 32:
        raise SheetSyncError(
            "Faltan APPS_SCRIPT_WEBAPP_URL o SHEET_SYNC_SECRET en Vercel. "
            "Ambas deben estar en Production y requieren un nuevo despliegue."
        )
    if not re.fullmatch(r"https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec", url):
        raise SheetSyncError("La URL de Google Apps Script en Vercel no es una implementación /exec válida.")
    try:
        payload = json.dumps({
            "action": "snapshot", "year": year, "month": month, "secret": secret,
        }).encode("utf-8")
        request = Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=35) as response:
            raw = response.read(25 * 1024 * 1024 + 1)
    except HTTPError as exc:
        if exc.code in (401, 403):
            detail = ("Google impide consultar el Web App. En Apps Script publica la aplicación "
                      "como 'Ejecutar como yo' y 'Cualquier persona', y vuelve a implementar.")
        elif exc.code in (404, 410):
            detail = ("La implementación de Google Apps Script no existe o fue reemplazada. "
                      "Actualiza APPS_SCRIPT_WEBAPP_URL en Vercel con la dirección /exec vigente.")
        else:
            detail = (f"Google Apps Script devolvió HTTP {exc.code}. "
                      "Revisa la implementación y las ejecuciones de Apps Script.")
        raise SheetSyncError(detail) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise SheetSyncError(
            "No se pudo establecer la conexión HTTPS con Google Apps Script. "
            "Revisa el despliegue del Web App y vuelve a probar la conexión."
        ) from exc

    if len(raw) > 25 * 1024 * 1024:
        raise SheetSyncError("El archivo de Google Sheets es demasiado grande para esta consulta.")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise SheetSyncError(
            "Google no devolvió JSON; probablemente mostró una página de acceso o autorización. "
            "Publica el Apps Script como aplicación web, 'Ejecutar como yo', "
            "con acceso 'Cualquier persona' y copia su URL /exec en Vercel."
        ) from exc
    if not isinstance(result, dict):
        raise SheetSyncError("Apps Script respondió con un formato incorrecto; revisa la versión implementada.")
    if result.get("ok") is not True:
        code = str(result.get("code") or "").strip().upper()
        error = str(result.get("error") or "").strip().lower()
        if code == "MISSING_SECRET":
            raise SheetSyncError(
                "Google Apps Script no tiene SHEET_SYNC_SECRET en Propiedades del script. "
                "Configúralo y publica una nueva versión del Web App."
            )
        if code == "UNAUTHORIZED" or "no autorizado" in error:
            raise SheetSyncError(
                "La clave de sincronización no coincide. Configura exactamente el mismo "
                "SHEET_SYNC_SECRET en Propiedades del script y en Vercel Production."
            )
        if code in ("SHEET_READ_ERROR", "SOURCE_READ_ERROR"):
            raise SheetSyncError(
                "Apps Script pudo recibir la solicitud, pero no leer BASE DE DATOS. "
                "Revisa el acceso de tu cuenta al documento, la pestaña BASE DE DATOS "
                "y el registro de Ejecuciones en Apps Script."
            )
        if "base de datos" in error:
            raise SheetSyncError(
                "La versión actual de Apps Script informó un error interno. "
                "Comprueba SHEET_SYNC_SECRET y CEK_API_URL en Propiedades del script, "
                "los permisos del documento y que hayas implementado la última versión de Code.gs."
            )
        raise SheetSyncError(
            "Apps Script rechazó la solicitud. Revisa sus propiedades, autorizaciones y Ejecuciones."
        )
    if result.get("year") != year or result.get("month") != month:
        raise SheetSyncError("Apps Script devolvió un período diferente del solicitado; no se aplicarán cambios.")
    values = result.get("values")
    if not isinstance(values, list) or not values or len(values) > 15000:
        raise SheetSyncError(
            "Apps Script no devolvió filas válidas de BASE DE DATOS. Revisa la fuente y el período."
        )
    return values


def _period_today() -> date:
    return datetime.now(ZoneInfo("America/Bogota")).date().replace(day=1)


def _past_period_still_open(period: date) -> bool:
    """A past month is eligible until its *monthly* formal close.

    At the end of the month all weekly programs may already be CERRADA.
    A last source refresh must still be possible, but _week_snapshots only
    updates GUARDADA weeks and completed weekly closures remain immutable.
    The month's operational boundary is based on the saved Thursday start.
    """
    with get_engine().connect() as conn:
        return bool(conn.execute(text("""
          SELECT
            EXISTS (
              SELECT 1 FROM programacion.programacion_semanal_v2 ps
              WHERE ps.semana_inicio >= :period
                AND ps.semana_inicio < (:period + INTERVAL '1 month')
                AND ps.estado IN ('GUARDADA','CERRADA')
            )
            AND NOT EXISTS (
              SELECT 1 FROM programacion.cierre_mensual_v2 cm
              WHERE cm.periodo=:period AND cm.estado <> 'ABIERTO'
            )
        """), {"period": period}).scalar())


def _validate_active_period(year: int, month: int) -> date:
    if not (2026 <= year <= 2100 and 1 <= month <= 12):
        raise SheetSyncError("El período solicitado no es válido.")
    period = date(year, month, 1)
    current = _period_today()
    if period < date(2026, 11, 1) or period > current:
        raise SheetSyncError("Solo se pueden sincronizar períodos desde noviembre de 2026, sin meses futuros.")
    if period < current and not _past_period_still_open(period):
        raise SheetSyncError(
            "El mes anterior solo puede actualizarse si tiene programación "
            "registrada y todavía no cuenta con cierre mensual formal."
        )
    return period


def _agent_state(conn, period: date) -> dict[str, Any]:
    # Apps Script is a single live agent. Its most recent heartbeat usually
    # belongs to the *current* month even if an earlier GUARDADA week needs
    # a late manual refresh. Verification here confirms agent connectivity;
    # sync_month() still validates the requested month's actual source rows.
    current = _period_today()
    row = conn.execute(text("""
      SELECT ultimo_contacto, ultimo_preflight, preflight_periodo, preflight_resumen,
             (ultimo_contacto > now()-interval '20 minutes') AS agente_activo,
             (preflight_periodo IN (:period,:current_period) AND
              ultimo_preflight > now()-interval '36 hours' AND
              COALESCE((preflight_resumen->>'unicas')::int,0)>0) AS fuente_verificada
      FROM programacion.google_sheet_sync_agent_v2 WHERE id=1
    """), {"period": period, "current_period": current}).mappings().first()
    return dict(row) if row else {"agente_activo": False, "fuente_verificada": False}


def probe_sheet_source(year: int, month: int) -> dict[str, Any]:
    """Comprueba conexión del agente, sin modificar Supabase ni cierres."""
    period = _validate_active_period(year, month)
    with get_engine().connect() as conn:
        agent = _agent_state(conn, period)
    if not agent.get("agente_activo"):
        if agent.get("ultimo_contacto"):
            raise SheetSyncError(
                "Google Apps Script se conectó anteriormente, pero no ha enviado "
                "señales en los últimos 20 minutos. Revisa Ejecuciones y "
                "Activadores del proyecto Apps Script; si el activador de cinco "
                "minutos falta o falla, ejecuta cekActivarSincronizacion una vez. "
                "Las sincronizaciones anteriores siguen guardadas."
            )
        raise SheetSyncError(
            "Google Apps Script todavía no ha registrado su primer contacto. "
            "Ejecuta cekActivarSincronizacion desde el editor de Apps Script "
            "y revisa Ejecuciones."
        )
    if not agent.get("fuente_verificada"):
        raise SheetSyncError(
            "El agente está conectado, pero no verificó las filas de BASE DE DATOS. "
            "En Apps Script ejecuta cekVerificarServidor y revisa Ejecuciones."
        )
    preview = agent.get("preflight_resumen") or {}
    return {
        "ok": True, "periodo": str(period), "hoja": "BASE DE DATOS",
        "periodo_agente": str(agent.get("preflight_periodo") or period),
        "filas": int(preview.get("filas", 0)),
        "ots_unicas_validas": int(preview.get("unicas", 0)),
        "filas_repetidas": int(preview.get("repetidas", 0)),
        "conflictos": int(preview.get("conflictos", 0)),
        "operaciones": int(preview.get("operaciones", 0)),
        "por_especialidad": preview.get("porEspecialidad") or {},
        "agente_conectado": True,
        "mensaje": (
            "Agente conectado. La verificación pertenece a la fuente general; "
            "el período seleccionado se verificará al sincronizar."
            if period < _period_today()
            else "Agente y fuente conectados; no se modificaron órdenes ni cierres."
        ),
    }


def record_agent_heartbeat(year: int, month: int, stats: dict[str, Any]) -> dict[str, Any]:
    period = _validate_active_period(year, month)
    filas = int(stats.get("filas") or 0)
    unicas = int(stats.get("unicas") or 0)
    if not (0 < unicas <= filas <= 15000):
        raise SheetSyncError("La fuente de datos no superó la validación de volumen.")
    preview = {
        "filas": filas,
        "unicas": unicas,
        "repetidas": int(stats.get("repetidas") or 0),
        "operaciones": int(stats.get("operaciones") or 0),
        "conflictos": int(stats.get("conflictos") or 0),
        "porEspecialidad": {
            str(k)[:10]: int(v)
            for k, v in (stats.get("porEspecialidad") or {}).items()
            if k in SPECIALTIES and isinstance(v, int) and 0 <= v <= 15000
        },
    }
    with get_engine().begin() as conn:
        conn.execute(text("""
          INSERT INTO programacion.google_sheet_sync_agent_v2(
            id,ultimo_contacto,ultimo_preflight,preflight_periodo,preflight_resumen,actualizado_en)
          VALUES (1,now(),now(),:period,CAST(:stats AS jsonb),now())
          ON CONFLICT (id) DO UPDATE SET
            ultimo_contacto=now(),ultimo_preflight=now(),
            preflight_periodo=EXCLUDED.preflight_periodo,
            preflight_resumen=EXCLUDED.preflight_resumen,actualizado_en=now()
        """), {"period":period,"stats":json.dumps(preview)})
    return {"ok": True, "agente_conectado": True, "periodo": str(period)}


from backend.services.v2_backlog_reconciliation import reconcile_available_backlog


def eligible_historical_backlog_targets() -> dict[str, Any]:
    """Read-only historical OT candidates for any saved open operational week.

    A week beginning in November can still need its October backlog evidence
    when Apps Script is already running in December. Only GUARDADA weeks
    are eligible; past formal weekly/monthly closures remain immutable.
    """
    period = _period_today()
    today = datetime.now(ZoneInfo("America/Bogota")).date()
    with get_engine().connect() as conn:
        targets = [dict(row) for row in conn.execute(text("""
          SELECT DISTINCT upper(btrim(o.numero_ot)) AS numero_ot,
                 o.especialidad, a.codigo AS activo_codigo,
                 COALESCE(o.plan_clave_software,'') AS plan_trabajo
          FROM programacion.programacion_item_v2 pi
          JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
          JOIN programacion.orden_mantenimiento o ON o.id=pi.orden_mantenimiento_id
          JOIN programacion.activo a ON a.id=o.activo_id
          LEFT JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
          WHERE ps.semana_inicio>=DATE '2026-11-01'
            AND ps.semana_inicio<=:today
            AND ps.estado='GUARDADA'
            AND o.periodo < date_trunc('month',ps.semana_inicio)::date
            AND COALESCE(p.es_operacion,false)=false
            AND NOT EXISTS (
              SELECT 1 FROM programacion.cierre_mensual_v2 cm
              WHERE cm.periodo=date_trunc('month',ps.semana_inicio)::date
                AND cm.estado <> 'ABIERTO'
            )
          UNION
          SELECT DISTINCT upper(btrim(o.numero_ot)) AS numero_ot,
                 o.especialidad,a.codigo AS activo_codigo,
                 COALESCE(o.plan_clave_software,'') AS plan_trabajo
          FROM programacion.backlog_v2 b
          JOIN programacion.orden_mantenimiento o ON o.id=b.orden_mantenimiento_id
          JOIN programacion.activo a ON a.id=o.activo_id
          JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
          WHERE b.estado_seguimiento='PENDIENTE_DISPONIBLE'
            AND o.periodo<date_trunc('month',CAST(:today AS date))::date
            AND NOT COALESCE(p.es_operacion,false)
            AND o.numero_ot IS NOT NULL
          ORDER BY numero_ot
          LIMIT 2001
        """), {"today":today}).mappings()]
    if len(targets) > 2000:
        raise SheetSyncError("Existen más de 2000 órdenes de backlog para validar. Requiere una revisión del alcance.")
    return {"ok":True,"periodo":str(period),"targets":targets}


def pending_sheet_sync_requests() -> dict[str, Any]:
    # A request for a past month must reach the Apps Script agent even after
    # midnight on the 1st. Only pending periods with an open saved week pass.
    current = _period_today()
    with get_engine().connect() as conn:
        requests = [
            {"id": int(row["id"]),
             "year": row["periodo"].year, "month": row["periodo"].month}
            for row in conn.execute(text("""
              SELECT sr.id,sr.periodo
              FROM programacion.google_sheet_sync_request_v2 sr
              WHERE sr.estado='PENDIENTE'
                AND sr.periodo>=DATE '2026-11-01'
                AND sr.periodo<=:current
                AND (
                  sr.periodo=:current
                  OR (
                    EXISTS (
                      SELECT 1 FROM programacion.programacion_semanal_v2 ps
                      WHERE ps.semana_inicio>=sr.periodo
                        AND ps.semana_inicio<(sr.periodo+INTERVAL '1 month')
                        AND ps.estado IN ('GUARDADA','CERRADA')
                    )
                    AND NOT EXISTS (
                      SELECT 1 FROM programacion.cierre_mensual_v2 cm
                      WHERE cm.periodo=sr.periodo AND cm.estado <> 'ABIERTO'
                    )
                  )
                )
              ORDER BY sr.solicitado_en ASC,sr.id ASC LIMIT 3
            """), {"current": current}).mappings()
        ]
    return {"ok":True,"requests":requests}


def queue_manual_sheet_sync(year: int, month: int) -> dict[str, Any]:
    period = _validate_active_period(year, month)
    with get_engine().begin() as conn:
        closure = conn.execute(text("""
          SELECT estado FROM programacion.cierre_mensual_v2 WHERE periodo=:period
        """), {"period":period}).scalar()
        if closure is not None and str(closure).upper() != "ABIERTO":
            raise SheetSyncError("El mes está cerrado. No se alterarán sus datos históricos.")
        agent = _agent_state(conn, period)
        # Do not reject a legitimate monthly load only because a five-minute
        # Apps Script trigger skipped a heartbeat. A verified BASE DE DATOS
        # snapshot is valid for 36 hours; the queue is durable and protected
        # by the admin session. A disconnected agent cannot complete the job
        # until its timer or a manual cekAtenderSolicitudes run resumes.
        if not agent.get("fuente_verificada"):
            raise SheetSyncError(
                "Google Apps Script aún no verificó BASE DE DATOS para este período. "
                "Ejecuta cekVerificarServidor desde Apps Script antes de cargar."
            )
        request_id = conn.execute(text("""
          INSERT INTO programacion.google_sheet_sync_request_v2(periodo,estado)
          VALUES (:period,'PENDIENTE')
          ON CONFLICT (periodo) WHERE (estado='PENDIENTE')
          DO UPDATE SET actualizado_en=now()
          RETURNING id
        """), {"period": period}).scalar_one()
    return {
        "ok": True, "estado": "PENDIENTE", "solicitud_id": int(request_id),
        "periodo": str(period),
        "agente_activo": bool(agent.get("agente_activo")),
        "mensaje": (
            "Solicitud guardada en cola. El agente no ha dado señales recientes: "
            "si no la procesa en su siguiente ejecución, abre Apps Script y "
            "ejecuta cekAtenderSolicitudes una vez."
            if not agent.get("agente_activo")
            else "Solicitud registrada. Apps Script la procesará en su siguiente revisión."
        ),
    }


def get_sheet_request_status(year: int, month: int) -> dict[str, Any]:
    period = date(year,month,1)
    with get_engine().connect() as conn:
        row = conn.execute(text("""
          SELECT id,estado,solicitado_en,actualizado_en,terminado_en,
                 resumen,error_resumido
          FROM programacion.google_sheet_sync_request_v2
          WHERE periodo=:period ORDER BY id DESC LIMIT 1
        """), {"period":period}).mappings().first()
    return dict(row) if row else {}


def ensure_pending_sheet_request(request_id: int, period: date) -> None:
    with get_engine().connect() as conn:
        match = conn.execute(text("""
          SELECT 1 FROM programacion.google_sheet_sync_request_v2
          WHERE id=:id AND periodo=:period AND estado='PENDIENTE'
        """), {"id":request_id,"period":period}).first()
    if not match:
        raise SheetSyncError("La solicitud ya se procesó, no existe o no corresponde al período.")


def complete_sheet_request(request_id: int, period: date, result: dict[str, Any]) -> None:
    with get_engine().begin() as conn:
        conn.execute(text("""
          UPDATE programacion.google_sheet_sync_request_v2
             SET estado='COMPLETADA',actualizado_en=now(),terminado_en=now(),
                 sincronizacion_id=:run,resumen=CAST(:summary AS jsonb)
           WHERE id=:id AND periodo=:period AND estado='PENDIENTE'
        """), {"id":request_id,"period":period,
               "run":result.get("sincronizacion_id"),
               "summary":json.dumps({k:result.get(k) for k in (
                   "ots_validas","estados_cambiados","nuevas",
                   "backlog_conciliado","conflictos","filas_periodo",
                   "seguimientos_actualizados","historicos_verificados"
               )})})


def error_sheet_request(request_id: int, period: date, message: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(text("""
          UPDATE programacion.google_sheet_sync_request_v2
             SET estado='ERROR',actualizado_en=now(),terminado_en=now(),
                 error_resumido=:message
           WHERE id=:id AND periodo=:period AND estado='PENDIENTE'
        """), {"id":request_id,"period":period,"message":str(message)[:400]})

def _lookup_plan(plans: dict[str, dict[str, Any]], plan: str) -> dict[str, Any] | None:
    return plans.get(_norm(plan))


def _write_change(conn, run_id: int, period: date, item: dict[str, Any], action: str,
                  order_id: int | None = None, before: str | None = None, after: str | None = None,
                  detail: str | None = None) -> None:
    conn.execute(text("""
        INSERT INTO programacion.google_sheet_sync_cambio_v2(
          sincronizacion_id,periodo,numero_ot,orden_mantenimiento_id,accion,
          estado_anterior,estado_nuevo,detalle)
        VALUES (:run,:period,:ot,:order_id,:action,:before,:after,:detail)
    """), {"run": run_id, "period": period, "ot": item["ot"], "order_id": order_id,
           "action": action, "before": before, "after": after, "detail": detail})


def _validate_historical_source(rows: list[dict[str, Any]], period: date) -> dict[str, dict[str, Any]]:
    """Validate historical evidence for provisional *current* month tracking only.

    This never writes into order status, backlog or old monthly/weekly closures.
    A later observation from the same OT takes precedence over an older one.
    """
    if len(rows) > 2000:
        raise SheetSyncError("Se recibieron demasiadas OT históricas.")
    selected: dict[str, dict[str, Any]] = {}
    conflicting: set[str] = set()
    for row in rows:
        ot = _norm(row.get("numero_ot"))
        spec = _norm(row.get("especialidad"))
        asset = _norm(row.get("activo_codigo"))
        plan = str(row.get("plan_trabajo") or "").strip()
        state = _status(row.get("estado"))
        try:
            origin = date(int(row.get("anio_fuente")), int(row.get("mes_fuente")), 1)
        except (TypeError, ValueError, OverflowError):
            continue
        if not re.fullmatch(r"OT-[0-9]+-[0-9]{2,4}", ot):
            continue
        if origin >= period or spec not in SPECIALTIES or not asset or not plan:
            continue
        if state != "FINALIZADA" or _operation(plan):
            continue
        candidate = {"numero_ot":ot,"especialidad":spec,"activo_codigo":asset,
                     "plan_trabajo":_norm(plan),"estado":"FINALIZADA",
                     "mes_fuente":origin}
        previous = selected.get(ot)
        if not previous or previous["mes_fuente"] < origin:
            selected[ot] = candidate
        elif previous["mes_fuente"] == origin and any(
            previous[key] != candidate[key]
            for key in ("especialidad","activo_codigo","plan_trabajo","estado")
        ):
            conflicting.add(ot)
    for ot in conflicting:
        selected.pop(ot,None)
    return selected


def _compatible_historical_source(item: dict[str, Any], historic: dict[str, Any],
                                  period: date) -> bool:
    """Only an exact same asset, specialty and plan from older PMP can count."""
    if not historic or item.get("order_period") is None or item["order_period"] >= period:
        return False
    if item.get("plan_operation"):
        return False
    return (
        _norm(item.get("specialty")) == historic["especialidad"]
        and _norm(item.get("activo_codigo")) == historic["activo_codigo"]
        and _norm(item.get("plan_clave_software")) == historic["plan_trabajo"]
        and historic["estado"] == "FINALIZADA"
    )


def _week_snapshots(conn, period: date, today: date, states: dict[str, dict[str, Any]],
                    trigger: str, historical: dict[str, dict[str, Any]] | None = None) -> int:
    weeks = conn.execute(text("""
      SELECT id FROM programacion.programacion_semanal_v2
      WHERE semana_inicio >= :period
        AND semana_inicio < (:period + INTERVAL '1 month')
        -- The saved operational week remains writable regardless of how many
        -- calendar days have elapsed, until the formal CERRADA transition.
        -- The selected month is already constrained by :period.
        AND semana_inicio <= :today
        AND estado = 'GUARDADA'
    """), {"period": period, "today": today}).scalars().all()
    saved = 0
    for week_id in weeks:
        items = conn.execute(text("""
          SELECT pi.id AS item_id,pi.orden_mantenimiento_id,pi.hh_programadas,
                 o.numero_ot,o.periodo AS order_period,o.especialidad AS specialty,
                 o.plan_clave_software,a.codigo AS activo_codigo,
                 COALESCE(p.es_operacion,false) AS plan_operation,
                 a.area_codigo,ra.descripcion AS area_nombre,
                 sm.estado AS manual_status
          FROM programacion.programacion_item_v2 pi
          JOIN programacion.orden_mantenimiento o ON o.id=pi.orden_mantenimiento_id
          JOIN programacion.activo a ON a.id=o.activo_id
          LEFT JOIN programacion.plan_trabajo p ON p.id=o.plan_trabajo_id
          LEFT JOIN programacion.activo ra ON ra.codigo='BA-' || a.area_codigo
          LEFT JOIN programacion.seguimiento_estado_manual_v2 sm ON sm.programacion_item_id=pi.id
          WHERE pi.programacion_id=:week ORDER BY pi.id
        """), {"week": week_id}).mappings().all()
        if not items:
            continue
        latest = conn.execute(text("""
          SELECT id,archivo_nombre FROM programacion.seguimiento_semanal_v2
          WHERE programacion_id=:week ORDER BY registrado_en DESC,id DESC LIMIT 1
        """), {"week": week_id}).mappings().first()
        prev_finished: set[int] = set(conn.execute(text("""
          SELECT DISTINCT si.orden_mantenimiento_id
          FROM programacion.seguimiento_semanal_item_v2 si
          JOIN programacion.seguimiento_semanal_v2 ss ON ss.id=si.seguimiento_id
          WHERE ss.programacion_id=:week AND si.finalizado=true
        """), {"week": week_id}).scalars())
        prepared: list[dict[str, Any]] = []
        for it in items:
            ot = _norm(it["numero_ot"])
            source = states.get(ot)
            from_history = False
            status = source["estado"] if source and not source["operation"] else None
            # A current-month observation takes precedence. A historic FINALIZADA
            # is eligible only for an OT from an earlier period scheduled in
            # this still-open week, with matching specialty, equipment and plan.
            if source is None:
                historic = (historical or {}).get(ot)
                if historic and _compatible_historical_source(it, historic, period):
                    status = "FINALIZADA"
                    from_history = True
            manual = it["manual_status"]
            if manual in ("FINALIZADA", "PENDIENTE", "ANULADA"):
                effective = manual
            elif status == "FINALIZADA" or int(it["orden_mantenimiento_id"]) in prev_finished:
                effective = "FINALIZADA"
            else:
                effective = status
            final = True if effective == "FINALIZADA" else False if effective == "PENDIENTE" else None
            prepared.append({
                "item_id": int(it["item_id"]), "order_id": int(it["orden_mantenimiento_id"]),
                "ot": it["numero_ot"], "area": it["area_codigo"], "area_name": it["area_nombre"],
                "hh": float(it["hh_programadas"] or 0),
                "status": status, "final": final,
                "match": ("GOOGLE_SHEETS_BASE_DE_DATOS" if source
                          else "GOOGLE_SHEETS_HISTORICO" if from_history
                          else "SIN_COINCIDENCIA"),
                "annulled": effective == "ANULADA",
            })
        # Evitar fotografías idénticas; conservar la precedencia de estados manuales.
        if latest and str(latest["archivo_nombre"] or "").startswith("GOOGLE_SHEETS_"):
            last_rows = conn.execute(text("""
              SELECT programacion_item_id,estado_calendario,finalizado
              FROM programacion.seguimiento_semanal_item_v2 WHERE seguimiento_id=:id
            """), {"id": latest["id"]}).mappings().all()
            before = {int(x["programacion_item_id"]): (x["estado_calendario"], x["finalizado"]) for x in last_rows}
            if len(before) == len(prepared) and all(
                before.get(x["item_id"]) == (x["status"], x["final"]) for x in prepared
            ):
                continue
        n = len(prepared)
        done = sum(x["final"] is True for x in prepared)
        pending = sum(x["final"] is False for x in prepared)
        ann = sum(x["annulled"] for x in prepared)
        hh_total = sum(x["hh"] for x in prepared)
        hh_done = sum(x["hh"] for x in prepared if x["final"] is True)
        hh_pending = sum(x["hh"] for x in prepared if x["final"] is False)
        hh_ann = sum(x["hh"] for x in prepared if x["annulled"])
        header_id = conn.execute(text("""
          INSERT INTO programacion.seguimiento_semanal_v2(
            programacion_id,archivo_nombre,registrado_por,
            total_items,finalizados,pendientes,sin_coincidencia,
            hh_programadas,hh_finalizadas,hh_pendientes,avance_ot_pct,avance_hh_pct,
            anuladas,hh_anuladas)
          VALUES (:week,'GOOGLE_SHEETS_BASE_DE_DATOS',:actor,
            :total,:done,:pending,:missing,:hh_total,:hh_done,:hh_pending,:pct,:hh_pct,
            :ann,:hh_ann) RETURNING id
        """), {
            "week": week_id, "actor": "SINCRONIZACION_" + trigger,
            "total": n, "done": done, "pending": pending,
            "missing": n - done - pending - ann,
            "hh_total": hh_total, "hh_done": hh_done, "hh_pending": hh_pending,
            "pct": round(100 * done / (n - ann), 1) if n > ann else 0,
            "hh_pct": round(100 * hh_done / (hh_total - hh_ann), 1) if hh_total > hh_ann else 0,
            "ann": ann, "hh_ann": hh_ann,
        }).scalar_one()
        conn.execute(text("""
          INSERT INTO programacion.seguimiento_semanal_item_v2(
            seguimiento_id,programacion_item_id,orden_mantenimiento_id,numero_ot,
            area_codigo,area_nombre,hh_programadas,estado_calendario,finalizado,coincidencia)
          VALUES (:tracking_id,:item_id,:order_id,:ot,
                  :area,:area_name,:hh,:status,:final,:match)
        """), [{**item, "tracking_id": header_id} for item in prepared])
        saved += 1
    return saved


def sync_month(*, year: int, month: int, trigger: str,
               values: list[list[Any]] | None = None,
               historical_states: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if trigger not in ("CRON", "MANUAL") or not (2020 <= year <= 2100 and 1 <= month <= 12):
        raise SheetSyncError("Parámetros de sincronización inválidos.")
    period = date(year, month, 1)
    today = datetime.now(ZoneInfo("America/Bogota")).date()
    if period > today.replace(day=1):
        raise SheetSyncError("No se puede sincronizar un mes futuro.")
    if period < date(2026, 11, 1):
        raise SheetSyncError("Los meses anteriores a noviembre de 2026 están protegidos.")
    if period < today.replace(day=1) and not _past_period_still_open(period):
        raise SheetSyncError(
            "No se puede sincronizar un mes anterior sin programación o "
            "con el cierre mensual formalizado. Los cierres semanales permanecen protegidos."
        )
    engine = get_engine()
    try:
        snapshot = values if values is not None else _read_sheet_apps_script(year, month)
        if not isinstance(snapshot, list) or not snapshot or len(snapshot) > 15000:
            raise SheetSyncError("La fotografía recibida está vacía o excede el límite seguro.")
        states, warnings, scan = _parse_rows(snapshot, period)
        if scan.get("filas_sin_plan"):
            with engine.connect() as conn:
                prior = {_norm(r["numero_ot"]): dict(r) for r in conn.execute(text("""
                    SELECT numero_ot,especialidad,activo_codigo,plan_trabajo,es_operacion
                    FROM programacion.google_sheet_ot_estado_v2
                    WHERE periodo=:period
                """), {"period": period}).mappings()}
            states, warnings, scan = _parse_rows(snapshot, period, prior)
            # A damaged formula may affect every row. Recover only when
            # nearly all previously observed OT remain identifiable, rather
            # than writing an incomplete weekly snapshot.
            matched = len(set(prior).intersection(states))
            if len(prior) >= 50 and matched * 100 < len(prior) * 95:
                raise SheetSyncError(
                    f"Fuente incompleta: {matched} de {len(prior)} OT previas identificadas. "
                    "Revisa PLAN DE TRABAJO en Google Sheets; no se aplicaron cambios."
                )
        # Parser conflicts block reconciliation. Later warnings about protected
        # historical closures must not prevent updating the available backlog.
        blocked_backlog_ots = {m.group(0) for warning in warnings
                               if (m:=re.search(r"OT-[0-9]+-[0-9]{2,4}",warning))}
        historical = _validate_historical_source(historical_states or [], period)
        if not states:
            raise SheetSyncError(
                "BASE DE DATOS no contiene órdenes válidas del período "
                f"{period:%Y-%m}. No se sobrescribirán los estados ni el "
                "seguimiento de la semana abierta."
            )
        if len(states) > 10000:
            raise SheetSyncError("La cantidad de OT supera el límite seguro por mes.")
    except SheetSyncError as exc:
        with engine.begin() as conn:
            conn.execute(text("""
              INSERT INTO programacion.google_sheet_sync_run_v2(
                periodo,origen,estado,error_resumido)
              VALUES (:period,:origin,'ERROR',:detail)
            """), {"period": period, "origin": trigger, "detail": str(exc)[:400]})
        raise
    try:
        with engine.begin() as conn:
            locked = conn.execute(text("SELECT pg_try_advisory_xact_lock(72026,1109)")).scalar_one()
            if not locked:
                return {"ok": False, "estado": "OMITIDA", "mensaje": "Otra sincronización está en curso."}
            month_close = conn.execute(text("""
              SELECT estado FROM programacion.cierre_mensual_v2 WHERE periodo=:period
            """), {"period": period}).scalar()
            if month_close and str(month_close).upper() != "ABIERTO":
                raise SheetSyncError("El mes ya está cerrado; no se sincronizarán ni modificarán sus datos.")
            if period < today.replace(day=1):
                # November is still editable only through its GUARDADA weeks.
                # Abort BEFORE persisting a run if the sheet's requested month
                # has disappeared or become an unexpectedly small fragment.
                prior_total = conn.execute(text("""
                  SELECT COUNT(*) FROM programacion.google_sheet_ot_estado_v2
                  WHERE periodo=:period
                """), {"period": period}).scalar_one()
                if prior_total >= 50 and len(states) < int(prior_total * 0.8):
                    raise SheetSyncError(
                        "Google Sheets devolvió demasiadas OT menos para "
                        f"{period:%Y-%m}: {len(states)} frente a "
                        f"{prior_total} previamente registradas. No se "
                        "actualizaron datos ni semanas."
                    )
            run_id = conn.execute(text("""
              INSERT INTO programacion.google_sheet_sync_run_v2(periodo,origen,estado)
              VALUES (:period,:origin,'COMPLETADA') RETURNING id
            """), {"period": period, "origin": trigger}).scalar_one()

            assets = {_norm(r["codigo"]): int(r["id"]) for r in conn.execute(text(
                "SELECT id,codigo FROM programacion.activo"
            )).mappings()}
            plans: dict[str, dict[str, Any]] = {}
            for r in conn.execute(text("""
              SELECT id,grupo,plan_trabajo,descripcion_plan_trabajo,orden_tipo,es_operacion
              FROM programacion.plan_trabajo
            """)).mappings():
                plan = dict(r)
                plans.setdefault(_norm(f"{r['grupo']}-{r['plan_trabajo']}"), plan)
                plans.setdefault(_norm(f"{r['grupo']}-{r['descripcion_plan_trabajo']}"), plan)

            ots = list(states)
            previous: dict[str, list[dict[str, Any]]] = {}
            for r in conn.execute(text("""
              SELECT o.id,o.numero_ot,o.periodo,o.estado,o.especialidad,
                b.id AS backlog_id,b.estado_seguimiento,
                EXISTS(
                  SELECT 1 FROM programacion.programacion_item_v2 pi
                  JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
                  WHERE pi.orden_mantenimiento_id=o.id AND ps.estado='CERRADA'
                ) AS has_closed,
                EXISTS(
                  SELECT 1 FROM programacion.programacion_item_v2 pi
                  JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
                  WHERE pi.orden_mantenimiento_id=o.id AND ps.estado='CERRADA'
                    AND (COALESCE(pi.finalizado,false) OR COALESCE(pi.anulado,false))
                ) AS has_closed_resolved,
                EXISTS(SELECT 1 FROM programacion.programacion_item_v2 pi
                       WHERE pi.orden_mantenimiento_id=o.id) AS has_programming
              FROM programacion.orden_mantenimiento o
              LEFT JOIN programacion.backlog_v2 b ON b.orden_mantenimiento_id=o.id
              WHERE upper(btrim(o.numero_ot)) = ANY(CAST(:ots AS text[]))
              ORDER BY o.periodo DESC,o.id DESC
            """), {"ots": ots}).mappings():
                previous.setdefault(_norm(r["numero_ot"]), []).append(dict(r))

            counts: Counter[str] = Counter()
            group_ops: Counter[tuple[str, str]] = Counter()
            prior_end = period - timedelta(days=1)
            prior_snapshots = {
                _norm(r["numero_ot"]): r["estado"]
                for r in conn.execute(text("""
                    SELECT numero_ot,estado FROM programacion.google_sheet_ot_estado_v2
                    WHERE periodo=:period
                """), {"period": period}).mappings()
            }
            existing_operations = {
                _norm(ot) for ot in conn.execute(text("""
                    SELECT numero_ot FROM programacion.operacion_exclusion_detalle_v2
                    WHERE periodo=:period
                """), {"period": period}).scalars()
            }
            # Pre-create missing BA- assets using one set-based statement.
            # The old per-OT INSERT did hundreds of database round-trips and
            # exceeded the Vercel function timeout for a full monthly import.
            required_assets: dict[str, dict[str, Any]] = {}
            for ot, item in states.items():
                plan = _lookup_plan(plans,item["plan"])
                if (item["operation"] or item.get("plan_recuperado") or item["source_year"] != year
                        or previous.get(ot) or not plan or plan["es_operacion"]):
                    continue
                code = _norm(item["asset"])
                if code.startswith("BA-") and code not in assets:
                    required_assets.setdefault(code, {
                        "code": item["asset"],
                        "description": item["asset_description"],
                        "criticality": (item["criticidad"]
                                        if item["criticidad"] in ("A","B","C") else None),
                        "row": item["row"],
                    })
            if required_assets:
                for group in _chunks(list(required_assets.values()), 500):
                    conn.execute(text("""
                      INSERT INTO programacion.activo(
                        codigo,descripcion,criticidad,habilitado,fila_origen)
                      SELECT s.code,s.description,s.criticality,true,s.row
                      FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                        AS s(code text,description text,criticality varchar,row integer)
                      ON CONFLICT (codigo) DO NOTHING
                    """), {"payload": json.dumps(group,ensure_ascii=False)})
                for row in conn.execute(text("""
                    SELECT id,codigo FROM programacion.activo
                    WHERE upper(btrim(codigo)) = ANY(CAST(:codes AS text[]))
                """), {"codes": list(required_assets)}).mappings():
                    assets[_norm(row["codigo"])] = int(row["id"])

            observations: list[dict[str, Any]] = []
            source_changes: list[dict[str, Any]] = []
            new_orders: list[dict[str, Any]] = []
            operation_details: list[dict[str, Any]] = []
            for ot, item in states.items():
                found = previous.get(ot, [])
                order = next((x for x in found if x["periodo"] == period), None) or (found[0] if found else None)
                plan = _lookup_plan(plans, item["plan"])
                if item["operation"]:
                    counts["operaciones"] += 1
                    group_ops[(item["plan"], item["spec"])] += 1
                    # Excluidas: no crear PMP ni afectar los indicadores de cumplimiento.
                    if ot not in existing_operations:
                        operation_details.append({
                            "period": str(period), "row": item["row"],
                            "ot": ot, "asset": item["asset"], "plan": item["plan"],
                            "title": item["title"], "spec": item["spec"],
                            "state": item["estado"],
                            "minutes": str(item["minutes"]) if item["minutes"] is not None else None,
                            "plan_id": plan["id"] if plan else None,
                        })
                elif order is None:
                    if item.get("plan_recuperado"):
                        warnings.append(f"{ot}: plan recuperado; no se crea OT sin plan vigente en origen")
                        counts["conflictos"] += 1
                    elif item["source_year"] != year:
                        warnings.append(f"{ot}: orden heredada sin registro previo; requiere revisión manual")
                        counts["conflictos"] += 1
                    elif not plan or plan["es_operacion"]:
                        warnings.append(f"{ot}: plan no encontrado o clasificado como OPERACIÓN")
                        counts["conflictos"] += 1
                    else:
                        asset_id = assets.get(_norm(item["asset"]))
                        if asset_id is None:
                            warnings.append(f"{ot}: código de equipo inválido; requiere revisión")
                            counts["conflictos"] += 1
                        else:
                            key = hashlib.sha256(f"{period.isoformat()}|OT|{ot}|1".encode()).hexdigest()
                            new_orders.append({
                                "key": key, "period": str(period), "ot": ot, "asset_id": asset_id,
                                "plan_id": plan["id"], "plan": item["plan"], "title": item["title"],
                                "spec": item["spec"], "kind": plan["orden_tipo"] or "PREV",
                                "minutes": str(item["minutes"]) if item["minutes"] is not None else None,
                                "state": "ABIERTO" if item["estado"] == "PENDIENTE" else item["estado"],
                                "row": item["row"],
                            })
                else:
                    if item["spec"] != order["especialidad"]:
                        warnings.append(f"{ot}: especialidad diferente; se conservó el maestro")
                        counts["conflictos"] += 1
                    elif not item["operation"]:
                        if order["periodo"] == period and not order["has_closed"]:
                            old = _status(order["estado"])
                            new = item["estado"]
                            if old in ("FINALIZADA", "ANULADA") and new == "PENDIENTE":
                                counts["conflictos"] += 1
                                warnings.append(f"{ot}: estado retrocedió a PENDIENTE; sin cambios por seguridad")
                            elif old != new:
                                conn.execute(text("""
                                  UPDATE programacion.orden_mantenimiento
                                  SET estado=:state,actualizado_en=now()
                                  WHERE id=:id
                                """), {"state": "ABIERTO" if new == "PENDIENTE" else new, "id": order["id"]})
                                counts["estados_cambiados"] += 1
                                _write_change(conn,run_id,period,item,"CAMBIO_ESTADO",order["id"],before=old,after=new)
                        elif order["periodo"] < period:
                            # Los cierres de octubre son inmutables. El estado
                            # actualizado del backlog sí pertenece a noviembre.
                            if (item["estado"] == "PENDIENTE" and not order["backlog_id"]
                                    and not order["has_closed_resolved"]
                                    and _status(order["estado"]) not in ("FINALIZADA","ANULADA")):
                                conn.execute(text("""
                                  INSERT INTO programacion.backlog_v2(
                                    orden_mantenimiento_id,semana_origen_inicio,semana_origen_fin,
                                    especialidad,motivo,movido_por,estado_seguimiento,
                                    primera_semana_origen_inicio,primera_semana_origen_fin)
                                  VALUES (:id,:from,:to,:spec,
                                    'ARRASTRE DESDE BASE DE DATOS GOOGLE SHEETS',
                                    'SINCRONIZACION_GOOGLE_SHEETS','PENDIENTE_DISPONIBLE',:from,:to)
                                  ON CONFLICT (orden_mantenimiento_id) DO NOTHING
                                """), {"id": order["id"], "from": prior_end, "to": prior_end, "spec": order["especialidad"]})
                                counts["backlog_conciliado"] += 1
                                _write_change(conn,run_id,period,item,"BACKLOG_AGREGADO",order["id"])
                            # Available backlog is reconciled below using exact cross-period evidence.
                        elif order["has_closed"]:
                            if _status(order["estado"]) != item["estado"]:
                                counts["conflictos"] += 1
                                warnings.append(f"{ot}: cierre histórico protegido; estado de origen diferente")

                old_status = prior_snapshots.get(ot)
                if old_status != item["estado"]:
                    source_changes.append({
                        "run": run_id, "period": str(period), "ot": ot,
                        "order_id": order["id"] if order else None,
                        "action": "OBSERVACION_ORIGEN",
                        "before": old_status, "after": item["estado"],
                    })
                observations.append({
                    "period": str(period), "ot": ot, "spec": item["spec"],
                    "state": item["estado"], "plan": item["plan"],
                    "asset": item["asset"], "operation": item["operation"],
                    "row": item["row"], "run": run_id,
                })

            # Bulk insert all new OT within this transaction. If any statement
            # fails, PostgreSQL rolls back *everything* including the run.
            for group in _chunks(new_orders, 400):
                inserted = conn.execute(text("""
                    INSERT INTO programacion.orden_mantenimiento(
                      source_key,periodo,numero_ot,activo_id,plan_trabajo_id,
                      plan_clave_software,titulo,especialidad,orden_tipo,
                      tiempo_planeado_min,estado,fila_origen)
                    SELECT s.key,CAST(s.period AS date),s.ot,s.asset_id,s.plan_id,
                           s.plan,s.title,s.spec,s.kind,s.minutes,s.state,s.row
                    FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                      AS s(key text,period text,ot text,asset_id bigint,
                           plan_id bigint,plan text,title text,spec text,
                           kind text,minutes numeric,state text,row integer)
                    ON CONFLICT (source_key) DO NOTHING
                    RETURNING id,numero_ot
                """), {"payload": json.dumps(group,ensure_ascii=False)}).mappings().all()
                for row in inserted:
                    ot = _norm(row["numero_ot"])
                    counts["nuevas"] += 1
                    source_changes.append({
                        "run": run_id, "period": str(period), "ot": ot,
                        "order_id": int(row["id"]), "action": "NUEVA_OT",
                        "before": None, "after": states[ot]["estado"],
                    })

            # The current source is authoritative for OPERACIÓN. Record its
            # exclusions in bulk, never creating them as maintenance OT.
            for group in _chunks(operation_details, 400):
                conn.execute(text("""
                    INSERT INTO programacion.operacion_exclusion_detalle_v2(
                      periodo,fila_origen,numero_ot,activo_codigo,
                      plan_clave_software,titulo,especialidad,estado,
                      tiempo_planeado_min,plan_trabajo_id,motivo,origen)
                    SELECT CAST(s.period AS date),s.row,s.ot,s.asset,
                           s.plan,s.title,s.spec,s.state,s.minutes,s.plan_id,
                           'OPERACION','GOOGLE_SHEETS_BASE_SYNC'
                    FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                      AS s(period text,row integer,ot text,asset text,plan text,
                           title text,spec text,state text,minutes numeric,plan_id bigint)
                """), {"payload": json.dumps(group,ensure_ascii=False)})

            # Alta y actualización de fotografías en lotes: no realizar miles
            # de viajes SQL por cada consulta diaria de BASE DE DATOS.
            for offset in range(0, len(observations), 500):
                batch = observations[offset:offset + 500]
                conn.execute(text("""
                  INSERT INTO programacion.google_sheet_ot_estado_v2(
                    periodo,numero_ot,especialidad,estado,plan_trabajo,activo_codigo,
                    es_operacion,hoja_fila,observado_en,actualizado_en,ultima_sincronizacion_id)
                  SELECT CAST(s.period AS date),s.ot,s.spec,s.state,s.plan,s.asset,
                         s.operation,s.row,now(),now(),s.run
                  FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                    AS s(period text,ot text,spec text,state text,plan text,asset text,
                         operation boolean,row integer,run bigint)
                  ON CONFLICT(periodo,numero_ot)
                  DO UPDATE SET estado=EXCLUDED.estado,especialidad=EXCLUDED.especialidad,
                    plan_trabajo=EXCLUDED.plan_trabajo,activo_codigo=EXCLUDED.activo_codigo,
                    es_operacion=EXCLUDED.es_operacion,hoja_fila=EXCLUDED.hoja_fila,
                    observado_en=CASE WHEN programacion.google_sheet_ot_estado_v2.estado IS DISTINCT FROM EXCLUDED.estado
                                      THEN now() ELSE programacion.google_sheet_ot_estado_v2.observado_en END,
                    actualizado_en=now(),ultima_sincronizacion_id=EXCLUDED.ultima_sincronizacion_id
                """), {"payload": json.dumps(batch)})
            for offset in range(0,len(source_changes),500):
                conn.execute(text("""
                  INSERT INTO programacion.google_sheet_sync_cambio_v2(
                    sincronizacion_id,periodo,numero_ot,orden_mantenimiento_id,
                    accion,estado_anterior,estado_nuevo)
                  SELECT s.run,CAST(s.period AS date),s.ot,s.order_id,
                         s.action,s.before,s.after
                  FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                    AS s(run bigint,period text,ot text,order_id bigint,action text,
                         before text,after text)
                """), {"payload": json.dumps(source_changes[offset:offset+500])})

            # Update operation totals using one upsert for all plan groups.
            operation_totals = [
                {"plan": plan, "spec": spec, "quantity": quantity}
                for (plan,spec), quantity in group_ops.items()
            ]
            for group in _chunks(operation_totals, 400):
                conn.execute(text("""
                  INSERT INTO programacion.operacion_exclusion_periodo_v2(
                    periodo,plan_clave_software,especialidad,cantidad,motivo,origen)
                  SELECT :period,s.plan,s.spec,s.quantity,'OPERACION',
                         'GOOGLE_SHEETS_BASE_SYNC'
                  FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                    AS s(plan text,spec text,quantity integer)
                  ON CONFLICT(periodo,plan_clave_software,especialidad)
                  DO UPDATE SET cantidad=EXCLUDED.cantidad,actualizado_en=now()
                """), {"period": period, "payload": json.dumps(group,ensure_ascii=False)})
            # Only current-period sync reconciles the live available queue.
            if period == today.replace(day=1):
                counts["backlog_conciliado"] += reconcile_available_backlog(
                    conn,run_id,period,historical,
                    blocked=blocked_backlog_ots
                )
            weekly_count = _week_snapshots(conn,period,today,states,trigger,historical)
            counts["seguimientos"] = weekly_count
            counts["historicos_recibidos"] = len(historical)
            counts["conflictos"] += scan.get("duplicados_conflictivos",0)
            summary = {"fuente": "BASE DE DATOS", "periodo": str(period),
                       "filas_periodo": scan.get("filas_periodo",0),
                       "filas_repetidas": scan.get("filas_repetidas",0),
                       "filas_sin_plan_fuente": scan.get("filas_sin_plan",0),
                       "planes_recuperados": scan.get("planes_recuperados",0),
                       "ots_validas": len(states),
                       "nuevas": counts["nuevas"], "estados_cambiados": counts["estados_cambiados"],
                       "backlog_conciliado": counts["backlog_conciliado"],
                       "operaciones": counts["operaciones"],
                       "seguimientos_actualizados": counts["seguimientos"],
                       "historicos_verificados": counts["historicos_recibidos"],
                       "conflictos": counts["conflictos"], "advertencias": warnings[:80],
                       "omitidas_por_datos": len(warnings)}
            conn.execute(text("""
              UPDATE programacion.google_sheet_sync_run_v2
              SET terminado_en=now(),filas_leidas=:read,ots_validas=:valid,
                ots_nuevas=:new,estados_cambiados=:changes,backlog_conciliado=:backlog,
                exclusiones_operacion=:ops,seguimientos_actualizados=:weekly,
                conflictos=:conflicts,resumen=CAST(:summary AS jsonb)
              WHERE id=:id
            """), {"id": run_id, "read": scan.get("filas_periodo",0), "valid": len(states),
                    "new": counts["nuevas"], "changes": counts["estados_cambiados"],
                    "backlog": counts["backlog_conciliado"], "ops": counts["operaciones"],
                    "weekly": weekly_count, "conflicts": counts["conflictos"],
                    "summary": json.dumps(summary,ensure_ascii=False)})
            return {"ok": True, "estado": "COMPLETADA", "sincronizacion_id": run_id, **summary}
    except SheetSyncError:
        raise
    except Exception as exc:
        # La transacción hace rollback completo; registrar solo error clasificado.
        with engine.begin() as conn:
            conn.execute(text("""
              INSERT INTO programacion.google_sheet_sync_run_v2(periodo,origen,estado,error_resumido)
              VALUES (:period,:origin,'ERROR',:detail)
            """), {"period": period, "origin": trigger, "detail": type(exc).__name__})
        raise SheetSyncError("No se completó la sincronización; no se aplicaron cambios parciales.") from exc


def weekly_finalized_outside_programming(*, year: int, month: int,
                                         specialty: str, week_start: date,
                                         week_end: date) -> dict[str, Any]:
    """Read-only first-detected FINALIZADA outside the selected programming.

    Detections in a saved calendar week belong to that week, even when the
    prior week was formally closed later on the same day. Outside the calendar
    window, detections remain eligible for the most recent week awaiting its
    formal close. A completed closure freezes eligibility at its timestamp.
    Exactly one week owns each detection, preventing double attribution.

    These timestamps are of Google Apps Script detection, never physical
    execution dates. Never rewrite historical closures or assign work dates.
    """
    if not (2026 <= year <= 2100 and 1 <= month <= 12):
        raise SheetSyncError("Período inválido.")
    spec = (specialty or "").strip().upper()
    if spec not in SPECIALTIES:
        raise SheetSyncError("Especialidad inválida.")
    period = date(year, month, 1)
    if (week_start.year != year or week_start.month != month
            or week_end < week_start
            or (week_end - week_start).days > 6):
        raise SheetSyncError("El rango seleccionado no corresponde a una semana de ese mes.")
    if period < date(2026, 11, 1):
        return {"periodo":str(period), "especialidad":spec,
                "semana_inicio":str(week_start), "semana_fin":str(week_end),
                "total":0, "fuera_del_mes":0, "programadas_otra_semana":0,
                "linea_base":0, "rows":[], "fuente":"SIN_HISTORIAL"}
    sql = text("""
      WITH semanas AS (
        SELECT ps.id,ps.semana_inicio,ps.semana_fin,ps.estado,
               COALESCE(ps.cierre_en,ps.cerrado_en) AS cierre_formal_en
        FROM programacion.programacion_semanal_v2 ps
        WHERE ps.especialidad=:spec
          AND ps.semana_inicio>=:period
          AND ps.semana_inicio<(:period + INTERVAL '1 month')
      ),
      primeras_finalizaciones AS (
        -- One and only one detection date per OT in this month; later
        -- repeated syncs must not inflate week totals.
        SELECT DISTINCT ON (c.numero_ot)
          c.numero_ot,
          COALESCE(r.terminado_en,r.iniciado_en) AS detectado_en,
          c.estado_anterior, r.id AS sincronizacion_id
        FROM programacion.google_sheet_sync_cambio_v2 c
        JOIN programacion.google_sheet_sync_run_v2 r
          ON r.id=c.sincronizacion_id
        WHERE c.periodo=:period AND r.periodo=:period
          AND r.estado='COMPLETADA'
          AND c.accion='OBSERVACION_ORIGEN'
          AND c.estado_nuevo='FINALIZADA'
        ORDER BY c.numero_ot,
                 COALESCE(r.terminado_en,r.iniciado_en), c.id
      ),
      fuente AS (
        SELECT pf.numero_ot,pf.detectado_en,pf.estado_anterior,
               pf.sincronizacion_id,
               gs.plan_trabajo,gs.activo_codigo,
               o.periodo AS periodo_origen,a.area_codigo,
               first_schedule.primera_semana_programada,
               (pf.detectado_en AT TIME ZONE 'America/Bogota')::date
                   > :week_end AS posterior_al_corte,
               EXISTS (
                 SELECT 1 FROM programacion.programacion_item_v2 pi
                 JOIN programacion.programacion_semanal_v2 ps
                   ON ps.id=pi.programacion_id
                 JOIN programacion.orden_mantenimiento po
                   ON po.id=pi.orden_mantenimiento_id
                 WHERE ps.especialidad=:spec
                   AND ps.semana_inicio=:week_start
                   AND ps.semana_fin=:week_end
                   AND upper(btrim(po.numero_ot))=pf.numero_ot
               ) AS programada_esta_semana,
               EXISTS (
                 SELECT 1 FROM programacion.programacion_item_v2 pi
                 JOIN programacion.programacion_semanal_v2 ps
                   ON ps.id=pi.programacion_id
                 JOIN programacion.orden_mantenimiento po
                   ON po.id=pi.orden_mantenimiento_id
                 WHERE ps.especialidad=:spec
                   AND ps.semana_inicio>=:period
                   AND ps.semana_inicio<(:period + INTERVAL '1 month')
                   AND upper(btrim(po.numero_ot))=pf.numero_ot
               ) AS programada_en_el_mes
        FROM primeras_finalizaciones pf
        JOIN programacion.google_sheet_ot_estado_v2 gs
          ON gs.numero_ot=pf.numero_ot
         AND gs.periodo=:period AND gs.especialidad=:spec
        LEFT JOIN LATERAL (
          SELECT o2.id,o2.periodo,o2.activo_id
          FROM programacion.orden_mantenimiento o2
          WHERE upper(btrim(o2.numero_ot))=pf.numero_ot
          ORDER BY (o2.periodo=:period) DESC,o2.periodo DESC,o2.id DESC
          LIMIT 1
        ) o ON TRUE
        LEFT JOIN programacion.activo a ON a.id=o.activo_id
        LEFT JOIN LATERAL (
          SELECT MIN(ps.semana_inicio) AS primera_semana_programada
          FROM programacion.programacion_item_v2 pi
          JOIN programacion.programacion_semanal_v2 ps
            ON ps.id=pi.programacion_id
          JOIN programacion.orden_mantenimiento po
            ON po.id=pi.orden_mantenimiento_id
          WHERE upper(btrim(po.numero_ot))=pf.numero_ot
        ) first_schedule ON TRUE
        -- Calendar precedence: e.g. a Nov 12 detection belongs to week 2
        -- (Nov 12-18), even if week 1 closes later on Nov 12.
        -- After the calendar cutoff, use the most recent unclosed week.
        -- One OT detection belongs to exactly one selected week.
        LEFT JOIN LATERAL (
          SELECT w.id,w.semana_inicio,w.semana_fin
          FROM semanas w
          WHERE w.semana_inicio <=
                (pf.detectado_en AT TIME ZONE 'America/Bogota')::date
            AND (w.estado <> 'CERRADA'
                 OR w.cierre_formal_en IS NULL
                 OR pf.detectado_en <= w.cierre_formal_en)
            AND (
                (pf.detectado_en AT TIME ZONE 'America/Bogota')::date
                    <= w.semana_fin
                OR w.estado <> 'CERRADA'
                OR (w.cierre_formal_en IS NOT NULL
                    AND pf.detectado_en <= w.cierre_formal_en)
            )
          ORDER BY
            CASE WHEN (pf.detectado_en AT TIME ZONE 'America/Bogota')::date
                      BETWEEN w.semana_inicio AND w.semana_fin
                 THEN 0 ELSE 1 END,
            w.semana_inicio DESC,w.id DESC
          LIMIT 1
        ) semana_responsable ON TRUE
        WHERE gs.estado='FINALIZADA' AND gs.es_operacion=FALSE
          AND (
            (semana_responsable.semana_inicio=:week_start
             AND semana_responsable.semana_fin=:week_end)
            OR (
              semana_responsable.id IS NULL
              AND (pf.detectado_en AT TIME ZONE 'America/Bogota')::date
                  BETWEEN :week_start AND :week_end
            )
          )
      )
      SELECT numero_ot,detectado_en,estado_anterior,sincronizacion_id,
             plan_trabajo,activo_codigo,periodo_origen,area_codigo,
             programada_en_el_mes,primera_semana_programada,
             posterior_al_corte,
             count(*) OVER()::int AS total_fuera_semana
      FROM fuente
      WHERE NOT programada_esta_semana
      ORDER BY detectado_en DESC,numero_ot
      LIMIT 2000
    """)
    with get_engine().connect() as conn:
        raw = [dict(row) for row in conn.execute(sql, {
            "period":period,"spec":spec,
            "week_start":week_start,"week_end":week_end,
        }).mappings()]
    total = int(raw[0]["total_fuera_semana"]) if raw else 0
    rows=[]
    month_outside=0
    baseline=0
    posteriores_al_corte=0
    for item in raw:
        elsewhere=bool(item["programada_en_el_mes"])
        month_outside+=int(not elsewhere)
        baseline+=int(item["estado_anterior"] is None)
        posteriores_al_corte+=int(bool(item.get("posterior_al_corte",False)))
        detected=item["detectado_en"]
        rows.append({
            "numero_ot":item["numero_ot"],
            "detectado_en":detected.isoformat() if detected else None,
            "estado_anterior":item["estado_anterior"],
            "sincronizacion_id":item["sincronizacion_id"],
            "plan_trabajo":item["plan_trabajo"],
            "activo_codigo":item["activo_codigo"],
            "area_codigo":item["area_codigo"],
            "programada_alguna_vez":item["primera_semana_programada"] is not None,
            "primera_semana_programada":(
                item["primera_semana_programada"].isoformat()
                if item["primera_semana_programada"] else None
            ),
            "periodo_origen":(
                item["periodo_origen"].isoformat()
                if item["periodo_origen"] else None
            ),
            "clasificacion":(
                "PROGRAMADA_OTRA_SEMANA" if elsewhere
                else "FUERA_PROGRAMACION_MES"
            ),
            "primera_observacion":item["estado_anterior"] is None,
        })
    return {
        "periodo":str(period),"especialidad":spec,
        "semana_inicio":str(week_start),"semana_fin":str(week_end),
        "total":total,"fuera_del_mes":month_outside,
        "programadas_otra_semana":len(raw)-month_outside,
        "linea_base":baseline,
        "posteriores_al_corte":posteriores_al_corte,
        "recortado":total>len(rows),"limite":2000,"rows":rows,
        "fuente":"CAMBIOS_GOOGLE_SHEETS",
        "criterio":"Primera detección de FINALIZADA atribuida a la semana calendario; después del corte se atribuye a la última semana elegible sin cierre formal. No indica fecha real de ejecución.",
    }


def finalized_outside_monthly_programming(*, year: int, month: int,
                                        specialty: str) -> dict[str, Any]:
    """Read-only list of Sheets-finalized OT absent from the month's scheduled OT.

    The source has no reliable actual completion date. This is a monthly
    classification, never a weekly closure, labor-hour adjustment, or KPI mutation.
    """
    if not (2026 <= year <= 2100 and 1 <= month <= 12):
        raise SheetSyncError("Período inválido.")
    spec = (specialty or "").strip().upper()
    if spec not in SPECIALTIES:
        raise SheetSyncError("Especialidad inválida.")
    period = date(year,month,1)
    if period < date(2026,11,1):
        return {"periodo":str(period), "especialidad":spec, "total":0,
                "del_mes":0,"arrastre":0,"sin_maestro":0,"rows":[],
                "limite":2000,"recortado":False}
    query = text("""
      WITH source AS (
        SELECT gs.numero_ot, gs.plan_trabajo, gs.activo_codigo, gs.observado_en,
               o.id AS orden_mantenimiento_id, o.periodo AS periodo_origen,
               b.id AS backlog_id, b.estado_seguimiento AS backlog_estado,
               a.area_codigo
        FROM programacion.google_sheet_ot_estado_v2 gs
        LEFT JOIN LATERAL (
          SELECT o2.id, o2.periodo, o2.activo_id
          FROM programacion.orden_mantenimiento o2
          WHERE upper(btrim(o2.numero_ot))=gs.numero_ot
          ORDER BY (o2.periodo=gs.periodo) DESC, o2.periodo DESC, o2.id DESC
          LIMIT 1
        ) o ON true
        LEFT JOIN programacion.backlog_v2 b ON b.orden_mantenimiento_id=o.id
        LEFT JOIN programacion.activo a ON a.id=o.activo_id
        WHERE gs.periodo=:period AND gs.especialidad=:spec
          AND gs.estado='FINALIZADA' AND gs.es_operacion=false
          AND NOT EXISTS (
            SELECT 1 FROM programacion.programacion_item_v2 pi
            JOIN programacion.programacion_semanal_v2 ps ON ps.id=pi.programacion_id
            JOIN programacion.orden_mantenimiento po ON po.id=pi.orden_mantenimiento_id
            WHERE ps.semana_inicio>=gs.periodo
              AND ps.semana_inicio<(gs.periodo + INTERVAL '1 month')
              AND ps.especialidad=gs.especialidad
              AND upper(btrim(po.numero_ot))=gs.numero_ot
          )
      )
      SELECT numero_ot,plan_trabajo,activo_codigo,observado_en,
             periodo_origen,backlog_id,backlog_estado,area_codigo,
             count(*) OVER()::int AS total_fuera
      FROM source
      ORDER BY numero_ot
      LIMIT 2000
    """)
    with get_engine().connect() as conn:
        raw = [dict(row) for row in conn.execute(query, {
            "period":period,"spec":spec,
        }).mappings()]
    total = int(raw[0]["total_fuera"]) if raw else 0
    rows = []
    from_month=0
    carried=0
    no_master=0
    for item in raw:
        original=item["periodo_origen"]
        if original == period:
            from_month += 1
        elif original is None:
            no_master += 1
        else:
            carried += 1
        rows.append({
          "numero_ot":item["numero_ot"],
          "plan_trabajo":item["plan_trabajo"],
          "activo_codigo":item["activo_codigo"],
          "area_codigo":item["area_codigo"],
          "periodo_origen":original.isoformat() if original else None,
          "es_backlog":item["backlog_id"] is not None,
          "estado_backlog":item["backlog_estado"],
          "observado_en":item["observado_en"],
        })
    return {
      "periodo":str(period),"especialidad":spec,
      "total":total,"del_mes":from_month,"arrastre":carried,
      "sin_maestro":no_master,
      "limite":2000,"recortado":total>len(rows),"rows":rows,
      "fuente":"GOOGLE_SHEETS_BASE_DE_DATOS",
      "nota":"Estado FINALIZADA observado en la fuente; no indica fecha real de ejecución ni cierre oficial.",
    }


def sync_status(year: int, month: int) -> dict[str, Any]:
    period = date(year,month,1)
    with get_engine().connect() as conn:
        rows = [dict(row) for row in conn.execute(text("""
          SELECT id,estado,origen,iniciado_en,terminado_en,
                 filas_leidas,ots_validas,ots_nuevas,estados_cambiados,
                 backlog_conciliado,exclusiones_operacion,seguimientos_actualizados,
                 conflictos,resumen,error_resumido
          FROM programacion.google_sheet_sync_run_v2
          WHERE periodo=:period ORDER BY iniciado_en DESC,id DESC LIMIT 100
        """), {"period":period}).mappings()]
        agent = _agent_state(conn,period)
        request = conn.execute(text("""
          SELECT id,estado,solicitado_en,actualizado_en,terminado_en,resumen,error_resumido
          FROM programacion.google_sheet_sync_request_v2
          WHERE periodo=:period ORDER BY id DESC LIMIT 1
        """), {"period":period}).mappings().first()
    ready = len(os.environ.get("SHEET_SYNC_SECRET","")) >= 32
    return {
      "configurado": ready,
      "cron_configurado": bool(agent.get("agente_activo")),
      "agente_activo": bool(agent.get("agente_activo")),
      "fuente_verificada": bool(agent.get("fuente_verificada")),
      "agente_ultimo_contacto": agent.get("ultimo_contacto"),
      "fuente_ultimo_preflight": agent.get("ultimo_preflight"),
      "fuente_resumen_preflight": agent.get("preflight_resumen") or {},
      "ultima_solicitud": dict(request) if request else None,
      "origen": "BASE DE DATOS · Google Apps Script PUSH",
      "horario": "≈06:00 America/Bogota + solicitudes cada 5 minutos",
      "periodo": str(period), "ultima": rows[0] if rows else None,
      "historial": rows,
    }
