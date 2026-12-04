import { useEffect, useState } from "react";
import {
  getSheetSyncStatus,
  getV2Dashboard,
  syncGoogleSheetNow,
} from "../api";

const MONTHS = [
  "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
  "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
];

const count = (value) => Number(value || 0).toLocaleString("es-CO");
const formattedDate = (value) => {
  if (!value) return "Sin sincronizaciones registradas";
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? "Fecha no disponible"
    : d.toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });
};

/**
 * Punto de carga mensual desde la fuente de verdad BASE DE DATOS.
 *
 * No acepta archivos ni reconstruye la base: usa exclusivamente la cola
 * autenticada de Apps Script y el mismo proceso que ya incorpora OT nuevas
 * al maestro de diciembre. No escribe programaciones semanales ni cierres.
 */
export default function MonthlyOrdersSync({
  year, month, accessRole = "viewer", onOpenPmp, onChanged,
}) {
  const [status, setStatus] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [requestId, setRequestId] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setStatus(null);
    setDashboard(null);
    setRequestId(null);
    setMessage("");
    setError("");

    Promise.allSettled([
      getSheetSyncStatus(year, month),
      getV2Dashboard(year, month),
    ]).then(([sync, pmp]) => {
      if (!active) return;
      if (sync.status === "fulfilled") {
        setStatus(sync.value);
        if (sync.value?.ultima_solicitud?.estado === "PENDIENTE") {
          setRequestId(sync.value.ultima_solicitud.id);
        }
      } else {
        setError(sync.reason?.message || "No se pudo consultar el estado de Google Sheets.");
      }
      if (pmp.status === "fulfilled") setDashboard(pmp.value);
      setLoading(false);
    });
    return () => { active = false; };
  }, [year, month]);

  useEffect(() => {
    if (!requestId) return;
    let active = true;
    let inFlight = false;

    async function checkRequest() {
      if (inFlight) return;
      inFlight = true;
      try {
        const sync = await getSheetSyncStatus(year, month);
        if (!active) return;
        setStatus(sync);
        const request = sync?.ultima_solicitud;
        if (Number(request?.id) !== Number(requestId)) return;

        if (request.estado === "COMPLETADA") {
          setRequestId(null);
          setError("");
          const result = request.resumen || {};
          setMessage(
            `Sincronización #${request.id} completada. ` +
            `${count(result.ots_validas)} OT verificadas, ` +
            `${count(result.nuevas)} órdenes nuevas incorporadas, ` +
            `${count(result.conflictos)} conflictos. ` +
            "Consulta el PMP del mes para revisar las órdenes disponibles."
          );
          try {
            const fresh = await getV2Dashboard(year, month);
            if (active) setDashboard(fresh);
            if (active) onChanged?.()?.catch?.(() => null);
          } catch {
            // La carga terminó; el indicador se puede consultar en PMP.
          }
        } else if (request.estado === "ERROR") {
          setRequestId(null);
          setError(
            request.error_resumido ||
            "Google Apps Script no pudo importar las OT. Se conservaron los datos previos."
          );
        }
      } catch (cause) {
        if (active) setError(
          cause?.message || "No se pudo comprobar el resultado de la solicitud."
        );
      } finally {
        inFlight = false;
      }
    }

    checkRequest();
    const timer = window.setInterval(checkRequest, 12000);
    return () => { active = false; window.clearInterval(timer); };
  }, [requestId, year, month]);

  async function handleImport() {
    if (accessRole !== "admin" || requestId || submitting) return;
    setSubmitting(true);
    setError("");
    setMessage("");
    try {
      const queued = await syncGoogleSheetNow(year, month);
      if (!queued?.solicitud_id || queued.estado !== "PENDIENTE") {
        throw new Error("La API no confirmó la solicitud de carga del mes.");
      }
      setRequestId(queued.solicitud_id);
      setMessage(
        `Solicitud #${queued.solicitud_id} registrada para ${MONTHS[month - 1]} ${year}. ` +
        (queued.mensaje ||
          "Google Apps Script debe leer BASE DE DATOS y enviar las OT a CEK Global MTTO.")
      );
    } catch (cause) {
      setError(cause?.message || "No se pudo solicitar la carga de órdenes.");
    } finally {
      setSubmitting(false);
    }
  }

  const last = status?.ultima;
  const sourcePreview = status?.fuente_resumen_preflight || {};
  const verifiedSourceRows = Number(sourcePreview.filas || 0);
  const verifiedUniqueOrders = Number(sourcePreview.unicas || 0);
  const verifiedOperations = Number(sourcePreview.operaciones || 0);
  const received = Number(last?.ots_validas || 0);
  const newOrders = Number(last?.ots_nuevas ?? last?.resumen?.nuevas ?? 0);
  const visiblePmp = Number(dashboard?.summary?.registros_pmp || 0);
  const busy = Boolean(requestId || submitting);
  const canImport = accessRole === "admin" && !loading && !busy;
  const period = `${MONTHS[month - 1]} ${year}`;

  return (
    <section className="v2-panel" aria-label="Cargar órdenes de mantenimiento del mes">
      <div className="v2-section-head">
        <div>
          <span className="v2-kicker">VINCULACIÓN MENSUAL · GOOGLE SHEETS</span>
          <h3>Cargar OT del mes</h3>
          <p>
            Carga las órdenes de <strong>{period}</strong> que ya están en la
            pestaña <strong>BASE DE DATOS</strong> de Google Sheets. El sistema
            identifica las OT nuevas, las vincula a sus equipos y planes
            registrados y excluye las actividades OPERACIÓN.
          </p>
          <p>
            No necesitas subir otro Excel. Las programaciones y cierres de
            meses anteriores se conservan sin cambios.
          </p>
        </div>
        <button
          type="button"
          className="v2-primary"
          onClick={handleImport}
          disabled={!canImport}
        >
          {submitting ? "Registrando solicitud..."
            : requestId ? "Cargando OT del mes..."
            : "Cargar OT desde Google Sheets"}
        </button>
      </div>

      {accessRole !== "admin" && (
        <p className="v2-warning">Solo el administrador puede iniciar esta carga.</p>
      )}

      {requestId && (
        <div className="v2-warning" role="status">
          Solicitud #{requestId} pendiente de procesar para {period}. Apps Script
          revisa la cola aproximadamente cada cinco minutos. No vuelvas a
          pulsar el botón: aquí aparecerá el resultado cuando se complete.
          {status && !status.agente_activo && (
            <span>
              {" "}El agente no ha comunicado actividad reciente. Para procesar
              esta solicitud, abre Apps Script y ejecuta
              {" "}<strong>cekAtenderSolicitudes</strong> una vez.
              No borres ni recrees la programación ni los activadores.
            </span>
          )}
        </div>
      )}
      {message && <div className="v2-success" role="status">{message}</div>}
      {error && <div className="v2-error" role="alert">{error}</div>}

      {status && !status.agente_activo && !requestId && (
        <p className="v2-warning">
          Google Apps Script no ha comunicado actividad reciente.
          {status.agente_ultimo_contacto && (
            <> Último contacto: {formattedDate(status.agente_ultimo_contacto)}.</>
          )}
          {" "}Puedes dejar la carga en cola si la fuente está verificada.
          Para procesarla, revisa los activadores de Apps Script o ejecuta
          <strong> cekAtenderSolicitudes</strong> una vez desde el editor.
        </p>
      )}
      {status?.fuente_verificada && verifiedSourceRows > 0 && (
        <div className="v2-success" role="status" style={{ marginTop: 12 }}>
          <strong>BASE DE DATOS verificada:</strong>{" "}
          {count(verifiedSourceRows)} filas ·
          {" "}{count(verifiedUniqueOrders)} OT únicas ·
          {" "}{count(verifiedOperations)} registros OPERACIÓN.
          {" "}Esta verificación es más reciente que la última sincronización
          completada cuando las cantidades no coinciden. Las OT aún no se han
          incorporado al PMP hasta finalizar una nueva solicitud.
        </div>
      )}

      <div className="v2-program-review-actions" style={{ marginTop: 16, flexWrap: "wrap" }}>
        <div className="v2-panel" style={{ minWidth: 190, flex: "1 1 190px", margin: 0 }}>
          <span className="v2-kicker">ÚLTIMA SINCRONIZACIÓN COMPLETADA</span>
          <h3>{loading ? "…" : count(received)} OT procesadas</h3>
          <small>{formattedDate(last?.terminado_en)}</small>
        </div>
        <div className="v2-panel" style={{ minWidth: 190, flex: "1 1 190px", margin: 0 }}>
          <span className="v2-kicker">OT NUEVAS EN LA ÚLTIMA CARGA</span>
          <h3>{loading ? "…" : count(newOrders)}</h3>
          <small>No se crean duplicados por número de OT.</small>
        </div>
        <div className="v2-panel" style={{ minWidth: 190, flex: "1 1 190px", margin: 0 }}>
          <span className="v2-kicker">PMP ACTUAL EN LA APLICACIÓN</span>
          <h3>{loading || !dashboard ? "…" : count(visiblePmp)} OT</h3>
          <small>Solo mantenimiento del período seleccionado.</small>
        </div>
      </div>

      {last && (
        <p style={{ marginTop: 12 }}>
          Última sincronización: <strong>{last.estado}</strong> ·
          {" "}{count(last.conflictos)} conflictos detectados ·
          {" "}{count(last.exclusiones_operacion)} órdenes clasificadas como OPERACIÓN.
          Las OT con planes sin identificar o datos inválidos requieren revisión.
        </p>
      )}

      <div className="v2-program-review-actions" style={{ marginTop: 12 }}>
        <button type="button" onClick={onOpenPmp}>
          Ver PMP del mes
        </button>
      </div>
    </section>
  );
}
