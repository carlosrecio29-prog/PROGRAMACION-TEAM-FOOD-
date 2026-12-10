import { useEffect, useMemo, useState } from "react";
import {monthWeeks,initialWeekIndex} from "../features/planning/monthWeeks.js";
import {
  getV2WeekProgramming,
  getV2WeekClosure,
  previewV2WeekClosure,
  previewV2WeekClosureFromApi,
  uploadV2WeekClosure,
  closeV2WeekFromApi,
  downloadV2ProgressPdf,
  getV2ProgressPdfUrl,
  getWeeklyOutsideFinalizations,
} from "../api";
import Badge from "../shared/Badge";

const MONTHS = [
  "Enero",
  "Febrero",
  "Marzo",
  "Abril",
  "Mayo",
  "Junio",
  "Julio",
  "Agosto",
  "Septiembre",
  "Octubre",
  "Noviembre",
  "Diciembre",
];
const SPEC_NAMES = {
  MEC: "Mecánica",
  ELE: "Eléctrica",
  MET: "Metrología",
  SER: "Servicios",
};
const SPECS = ["MEC", "ELE", "MET", "SER"];

function number(v, d = 0) {
  const n = Number(v);
  return Number.isFinite(n) ? n : d;
}
function fmt(v, d = 1) {
  return number(v).toLocaleString("es-CO", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}
function when(value) {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString("es-CO", {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(value);
  }
}
const UNPLANNED_ORIGIN_LABELS = {
  PMP_NO_PROGRAMADO: "PMP NO PROGRAMADO",
  BACKLOG_NO_PROGRAMADO: "BACKLOG NO PROGRAMADO",
  PROGRAMADA_OTRA_SEMANA: "PROGRAMADA OTRA SEMANA",
  EMERGENTE_NO_PLANIFICADA: "EMERGENTE / NO PLANIFICADA",
};
export default function WeeklyClosure({ year, month, onOpenBacklog, accessRole = "viewer" }) {
  const weeks = useMemo(() => monthWeeks(year, month), [year, month]);
  const [weekIndex, setWeekIndex] = useState(() => initialWeekIndex(weeks));
  const [specialty, setSpecialty] = useState("MEC");
  const [programming, setProgramming] = useState(null);
  const [closure, setClosure] = useState(null);
  const [outsideFinalizations, setOutsideFinalizations] = useState(null);
  const [outsideError, setOutsideError] = useState("");
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [previewMode, setPreviewMode] = useState("excel");
  const [acceptMissing, setAcceptMissing] = useState(false);
  const [manualResolutions, setManualResolutions] = useState({});
  const problemRows = (preview?.rows || []).filter(
    row => row.finalizado === null && !row.anulado && !row.excluida_operacion
  );
  const noOtRows = problemRows.filter(row => row.coincidencia === "SIN_NUMERO_OT");
  const missingReasons = ["NO_ENCONTRADA", "NO_ENCONTRADA_SIN_OT"];
  const missingRows = problemRows.filter(row => missingReasons.includes(row.coincidencia));
  const conflictingRows = problemRows.filter(
    row => row.coincidencia !== "SIN_NUMERO_OT" && !missingReasons.includes(row.coincidencia),
  );
  const unresolvedNoOtRows = noOtRows.filter(row => {
    const resolution = manualResolutions[row.orden_mantenimiento_id] || {};
    return !(String(resolution.numero_ot || "").trim() || resolution.estado_manual);
  });
  const annulledWithoutComment = noOtRows.filter(row => {
    const resolution = manualResolutions[row.orden_mantenimiento_id] || {};
    return resolution.estado_manual === "ANULADA" && !String(resolution.comentario || "").trim();
  });
  const closureBlocked =
    conflictingRows.length > 0 ||
    unresolvedNoOtRows.length > 0 ||
    annulledWithoutComment.length > 0 ||
    (missingRows.length > 0 && !acceptMissing);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [exporting, setExporting] = useState(false);
  const week = weeks[Math.min(weekIndex, weeks.length - 1)] || weeks[0];

  async function load() {
    if (!week) return;
    try {
      setLoading(true);
      setError("");
      setMessage("");
      setOutsideFinalizations(null);
      setOutsideError("");
      const p = await getV2WeekProgramming(week.from, week.to, specialty);
      setProgramming(p);
      if (p.programming?.id) {
        const closureResult = await getV2WeekClosure(p.programming.id);
        setClosure(closureResult);
      } else {
        setClosure(null);
      }
      // Read-only audit: a closed week must still show finalized OT that
      // were not part of its saved programming. Never add these OT to
      // compliance or the set of scheduled work.
      if (year > 2026 || (year === 2026 && month >= 11)) {
        try {
          const data = await getWeeklyOutsideFinalizations(
            year, month, specialty, week.from, week.to
          );
          setOutsideFinalizations(data);
        } catch (cause) {
          setOutsideError(cause.message || "No se pudo consultar las OT fuera de la programación.");
        }
      }
    } catch (e) {
      setError(e.message);
      setProgramming(null);
      setClosure(null);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    setWeekIndex(initialWeekIndex(weeks));
  }, [month]);
  useEffect(() => {
    setPreview(null);
    setPreviewMode("excel");
    setAcceptMissing(false);
    setManualResolutions({});
    setFile(null);
    load();
  }, [week?.from, week?.to, specialty]);

  async function previewWeek() {
    const id = programming?.programming?.id;
    if (!id || !file) {
      setError("Selecciona una semana programada y la Lista de Calendario actualizada.");
      return;
    }
    try {
      setUploading(true);
      setError("");
      setPreview(null);
      setAcceptMissing(false);
      setManualResolutions({});
      const result = await previewV2WeekClosure(id, file);
      setPreview(result);
      setPreviewMode("excel");
    } catch (e) {
      setError(e.message || "No se pudo comparar el calendario.");
    } finally {
      setUploading(false);
    }
  }

  async function previewFromApi() {
    const id=programming?.programming?.id;
    if (!id) {
      setError("Primero guarda la programación de la especialidad y la semana.");
      return;
    }
    try {
      setUploading(true);
      setError("");
      setMessage("");
      setPreview(null);
      setAcceptMissing(false);
      setManualResolutions({});
      const result=await previewV2WeekClosureFromApi(id);
      setPreview(result);
      setPreviewMode("api");
      setFile(null);
      setMessage("Vista previa lista con los estados de BASE DE DATOS sincronizados; todavía no se cerró la semana.");
    } catch (e) {
      setError(e.message || "No se pudo consultar el cierre desde API.");
    } finally {
      setUploading(false);
    }
  }

  function updateNoOtResolution(orderId, patch) {
    setManualResolutions((current) => {
      const previous = current[orderId] || {};
      const next = { ...previous, ...patch };
      if (Object.prototype.hasOwnProperty.call(patch, "numero_ot") && String(patch.numero_ot || "").trim()) {
        next.estado_manual = "";
      }
      if (Object.prototype.hasOwnProperty.call(patch, "estado_manual") && patch.estado_manual) {
        next.numero_ot = "";
      }
      return { ...current, [orderId]: next };
    });
    setError("");
  }

  async function closeWeek() {
    const id = programming?.programming?.id;
    if (!id) {
      setError(
        "Primero debe existir una programación guardada para esta semana.",
      );
      return;
    }
    if (previewMode !== "api" && !file) {
      setError("Selecciona el Excel o primero compara los estados desde la API.");
      return;
    }
    if (!preview || Number(preview.programming?.id) !== Number(id)) {
      setError("Primero compara la fuente elegida con las OT guardadas; no se ha procesado el cierre.");
      return;
    }
    if (unresolvedNoOtRows.length > 0) {
      setError(
        `Hay ${unresolvedNoOtRows.length} actividad(es) sin OT. Asigna la OT o define si quedó FINALIZADA, PENDIENTE o ANULADA antes de cerrar.`,
      );
      return;
    }
    if (annulledWithoutComment.length > 0) {
      setError("Toda actividad ANULADA debe llevar un comentario indicando el motivo.");
      return;
    }
    if (missingRows.length > 0 && !acceptMissing) {
      setError("Marca la casilla para autorizar exclusivamente las OT verdaderamente ausentes.");
      return;
    }
    if (conflictingRows.length > 0) {
      setError(`La fuente tiene ${conflictingRows.length} OT con conflicto. Revisa el detalle resaltado; no se envían a backlog como si estuvieran ausentes.`);
      return;
    }
    if (closure?.programming?.estado === "CERRADA") {
      setError("Esta semana ya fue cerrada. Consulta el resultado; no se reemplazará su cierre.");
      return;
    }
    try {
      setUploading(true);
      setError("");
      setMessage("");
      const resolutions = noOtRows.map((row) => {
        const value = manualResolutions[row.orden_mantenimiento_id] || {};
        return {
          orden_mantenimiento_id: row.orden_mantenimiento_id,
          numero_ot: String(value.numero_ot || "").trim() || null,
          estado_manual: value.estado_manual || null,
          comentario: String(value.comentario || "").trim() || null,
        };
      });
      const result = previewMode === "api"
        ? await closeV2WeekFromApi(
            id, Number(preview.api_source?.sync_id), String(preview.api_source?.fingerprint || ""), acceptMissing, resolutions
          )
        : await uploadV2WeekClosure(id, file, "", resolutions);
      setClosure(result);
      await load();
      const s = result.summary || {};
      setMessage(
        `Cierre realizado: ${number(s.finalized)} finalizadas, ${number(s.pending)} pendientes, ${number(s.annulled)} anuladas, ${number(s.excluded_operation)} excluidas por OPERACIÓN y ${number(s.not_found)} no encontradas. ${number(s.moved_to_backlog)} OT quedaron en BACKLOG.`,
      );
      setFile(null);
      setPreview(null);
      setPreviewMode("excel");
      setAcceptMissing(false);
      setManualResolutions({});
    } catch (e) {
      setError(e.message);
    } finally {
      setUploading(false);
    }
  }

  async function downloadClosureReport(version = "") {
    const id = programming?.programming?.id;
    if (!id) return;
    try {
      setExporting(true); setError("");
      await downloadV2ProgressPdf(year, month, id, version);
    } catch (e) {
      setError(e.message || "No se pudo generar el informe de cierre.");
    } finally {
      setExporting(false);
    }
  }

  const rows = closure?.rows || [];
  const summary = closure?.summary || {};
  const finalized = number(summary.finalized);
  const pending = number(summary.pending);
  const notFound = number(summary.not_found);
  const annulled = number(summary.annulled);
  const excludedOperation = number(summary.excluded_operation);
  const unchecked = number(summary.unchecked, rows.length);
  const verified = summary.verified === true;
  const hhTotal = number(summary.hh_programmed);
  const hhFinalized = number(summary.hh_finalized);
  const hhPending = number(summary.hh_pending);
  const hhAnnulled = number(summary.hh_annulled);
  const pct = number(summary.compliance_pct);

  return (
    <div className="v2-stack">
      <section className="tf-program-controls tf-closure-controls">
        <div className="tf-program-selectors">
          <label>
            <span>Semana</span>
            <select value={weekIndex} onChange={(event) => setWeekIndex(Number(event.target.value))}>
              {weeks.map((item, index) => (
                <option key={item.from} value={index}>
                  {item.transition ? "Transición" : `Semana ${item.weekNumber}`} · {item.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Especialidad</span>
            <select value={specialty} onChange={(event) => setSpecialty(event.target.value)}>
              {SPECS.map((item) => (
                <option key={item} value={item}>{item} · {SPEC_NAMES[item]}</option>
              ))}
            </select>
          </label>
          <div className="tf-tech-count">
            {loading
              ? "Consultando..."
              : programming?.programming?.id
                ? <>Programación <b>#{programming.programming.id}</b></>
                : "Sin programación guardada"}
          </div>
        </div>
      </section>

      {!programming?.programming?.id && !loading && (
        <section className="v2-panel v2-alert-panel">
          <div className="v2-section-head">
            <div>
              <span className="v2-kicker">SIN PROGRAMACIÓN</span>
              <h3>No hay una semana guardada para cerrar</h3>
              <p>
                Primero genera y guarda la programación de{" "}
                {SPEC_NAMES[specialty]} para {week?.label}.
              </p>
            </div>
          </div>
        </section>
      )}

      {programming?.programming?.id && (
        <>
          {closure?.programming?.estado === "CERRADA" && (
            <section className="v2-panel" style={{display:"flex",justifyContent:"space-between",alignItems:"center",gap:12,flexWrap:"wrap"}}>
              {error&&<div className="v2-error" role="alert" style={{flexBasis:"100%"}}>
                <b>Error en el informe:</b> {error}
              </div>}
              <div><span className="v2-kicker">CIERRE CONFIRMADO</span>
                <h3>Informe del cierre semanal</h3>
                <p>Estado final de las OT, HH estimadas y cumplimiento de la programación #{programming.programming.id}.</p>
              </div>
              <div className="weekly-tracking-board-actions">
                <button type="button" disabled={exporting} onClick={()=>downloadClosureReport()}>{exporting ? "Generando..." : "PDF cierre original"}</button>
                {accessRole==="admin" && <>
                  <button type="button" disabled={exporting} onClick={()=>downloadClosureReport("ajustada")}>PDF cierre ajustado</button>
                  <button type="button" className="v2-primary tf-export-general" disabled={exporting} onClick={()=>downloadClosureReport("general")}>PDF informe general</button>
                </>}
              </div>
              <a href={getV2ProgressPdfUrl(year,month,programming.programming.id)}
                target="_blank" rel="noopener noreferrer" style={{textDecoration:"underline"}}>
                Abrir PDF directamente
              </a>
            </section>
          )}
          {(year > 2026 || (year === 2026 && month >= 11)) && (
            <section className="v2-panel" aria-label="OT finalizadas fuera de la programación del cierre semanal">
              <div className="v2-section-head">
                <div>
                  <span className="v2-kicker">CONCILIACIÓN DE CIERRE · TRABAJOS FUERA DE PROGRAMACIÓN</span>
                  <h3>OT finalizadas fuera de la programación · Semana {week?.weekNumber || "de transición"}</h3>
                  <p>
                    {week?.from} al {week?.to} · {SPEC_NAMES[specialty]} ·
                    {closure?.programming?.estado === "CERRADA"
                      ? " semana cerrada."
                      : " resultado provisional antes del cierre."}
                    {" "}Se contabilizan OT cuya primera detección de FINALIZADA en Google Sheets
                    corresponde a esta semana según el historial de sincronización y que
                    no fueron programadas en ella. No se suman a las OT programadas,
                    su cumplimiento ni sus H-H. La fecha de detección no es necesariamente
                    la fecha real de ejecución.
                  </p>
                </div>
              </div>
              {loading ? (
                <p className="v2-empty">Consultando OT fuera de programación…</p>
              ) : outsideError ? (
                <div className="v2-warning" role="status">
                  No fue posible cargar las finalizaciones fuera de programación: {outsideError}
                </div>
              ) : outsideFinalizations?.fuente === "SIN_HISTORIAL" ? (
                <div className="v2-warning" role="status">
                  Sin historial de sincronización para calcular este indicador; no significa que
                  no se hayan realizado trabajos fuera de programación.
                </div>
              ) : outsideFinalizations ? (
                <>
                  <div className="v2-capacity-cards">
                    <div className="target">
                      <span>OT FINALIZADAS FUERA DE LA SEMANA</span>
                      <b>{number(outsideFinalizations.total)}</b>
                      <small>No estaban en la programación seleccionada</small>
                    </div>
                  </div>
                  <details className="v2-closure-result-details v2-closure-stored-result">
                    <summary>
                      Ver las {number(outsideFinalizations.total)} OT finalizadas fuera de la programación
                    </summary>
                    <div className="v2-table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>OT</th><th>Primera detección</th><th>Programación previa</th>
                            <th>Área</th><th>Equipo</th><th>Plan de trabajo</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(outsideFinalizations.rows || []).map((item) => (
                            <tr key={item.numero_ot}>
                              <td><b>{item.numero_ot}</b></td>
                              <td>{when(item.detectado_en)}</td>
                              <td>
                                {item.programada_alguna_vez
                                  ? `SÍ · primera semana ${item.primera_semana_programada || "—"}`
                                  : "NO · nunca registrada"}
                              </td>
                              <td>{item.area_codigo || "—"}</td>
                              <td>{item.activo_codigo || "—"}</td>
                              <td>{item.plan_trabajo || "—"}</td>
                            </tr>
                          ))}
                          {!number(outsideFinalizations.total) && (
                            <tr><td colSpan="6" className="v2-empty">
                              No hay OT finalizadas fuera de la programación detectadas en este corte.
                            </td></tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                    {outsideFinalizations.recortado && (
                      <p className="v2-warning">El listado se limitó a {number(outsideFinalizations.limite)} OT;
                        el contador refleja el total de la fuente.</p>
                    )}
                  </details>
                </>
              ) : (
                <p className="v2-empty">Sin resultado de conciliación disponible.</p>
              )}
            </section>
          )}

          <section className="v2-capacity-panel">
            <div className="v2-capacity-cards">
              <div>
                <span>H-H programadas</span>
                <b>{fmt(hhTotal, 1)}</b>
                <small>{rows.length} actividades de la semana</small>
              </div>
              <div className="target">
                <span>H-H finalizadas</span>
                <b>{verified ? fmt(hhFinalized, 1) : "—"}</b>
                <small>{verified ? `${finalized} finalizadas` : "pendiente de verificación"}</small>
              </div>
              <div>
                <span>H-H pendientes</span>
                <b>{verified ? fmt(hhPending, 1) : "—"}</b>
                <small>{verified ? `${pending + notFound} OT pasan a backlog` : "pendiente de verificación"}</small>
              </div>
              <div>
                <span>No encontradas</span>
                <b>{verified ? notFound : "—"}</b>
                <small>{verified ? "también se conservan en backlog" : "pendiente de verificación"}</small>
              </div>
              <div className={unchecked ? "remaining" : "complete"}>
                <span>{unchecked ? "Sin verificar" : "Cierre"}</span>
                <b>{verified ? fmt(pct, 0) + "%" : unchecked}</b>
                <small>
                  {unchecked
                    ? "carga el calendario actualizado"
                    : "de OT finalizadas"}
                </small>
              </div>
            </div>
            <div className="v2-progress-block">
              <div className="v2-progress-copy">
                <span>Cumplimiento semanal por H-H</span>
                <b>{verified ? `${fmt(pct, 1)}%` : "Pendiente"}</b>
              </div>
              <div className="v2-progress-track">
                <i style={{ width: `${verified ? Math.min(100, pct) : 0}%` }} />
              </div>
              <div className="v2-progress-foot">
                <span>{finalized} finalizadas</span>
                <span>
                  {rows.length} programadas · {fmt(hhTotal, 1)} H-H
                </span>
              </div>
            </div>
          </section>

          <section className="v2-panel">
            <div className="v2-section-head">
              <div>
                <span className="v2-kicker">ACTUALIZAR ESTADO</span>
                <h3>Cerrar la semana desde Google Sheets o Excel</h3>
                <p>
                  Puedes comparar directamente los estados de BASE DE DATOS ya
                  sincronizados, sin cargar archivos. Las OT pendientes o sin
                  validación se conservarán en backlog según el resultado confirmado.
                  El cierre histórico de otras semanas nunca se modificará.
                </p>
              </div>
              {closure?.programming?.estado === "CERRADA" ? (
                <Badge tone="ok">Semana cerrada</Badge>
              ) : (
                <Badge tone="warn">Pendiente de cierre</Badge>
              )}
            </div>
            <div className="v2-toolbar">
              <input
                type="file"
                accept=".xlsx"
                onChange={(e) => {
                  setFile(e.target.files?.[0] || null);
                  setPreview(null);
                  setPreviewMode("excel");
                  setAcceptMissing(false);
                  setManualResolutions({});
                  setError("");
                }}
              />
              <button type="button" className="v2-primary"
                disabled={uploading || closure?.programming?.estado === "CERRADA"}
                onClick={previewFromApi}>
                {uploading ? "Consultando..." : "1. Comparar desde API (sin Excel)"}
              </button>
              <button type="button"
                disabled={!file || uploading || closure?.programming?.estado === "CERRADA"}
                onClick={previewWeek}>
                {uploading ? "Comparando..." : "Comparar Excel"}
              </button>
              <button type="button"
                disabled={!preview || (previewMode !== "api" && !file) || uploading || closureBlocked ||
                  closure?.programming?.estado === "CERRADA"}
                onClick={closeWeek}>
                {uploading ? "Procesando..." : "2. Confirmar cierre semanal"}
              </button>
            </div>
            {preview && (
              <div className="v2-panel" style={{ marginTop: 12 }}>
                <span className="v2-kicker">VISTA PREVIA · NO MODIFICA LA BASE</span>
                <h3>Conciliación de la programación #{preview.programming?.id}</h3>
                {previewMode === "api" && (
                  <div className="v2-success" role="status">
                    Fuente: API Google Sheets · Última sincronización #{preview.api_source?.sync_id}
                    {" · "}{when(preview.api_source?.sync_at)}
                    {" · "}{number(preview.api_source?.from_month)} estados del mes
                    {" · "}{number(preview.api_source?.historic_finalized)} finalizaciones históricas verificadas
                    {" · "}{number(preview.api_source?.not_in_source)} sin validación en la fuente.
                    No se han cambiado órdenes ni se ha cerrado la semana.
                    Si acabas de modificar la programación, sincroniza Google Sheets antes de comparar;
                    las OT sin evidencia histórica verificada se mostrarán como no encontradas.
                  </div>
                )}
                <p><b>{preview.summary?.programmed}</b> OT programadas · <b>{preview.summary?.finalized}</b> finalizadas ·
                  <b> {preview.summary?.pending}</b> abiertas/pendientes ·
                  <b> {preview.summary?.annulled || 0}</b> anuladas ·
                  <b> {preview.summary?.excluded_operation || 0}</b> excluidas por OPERACIÓN ·
                  <b> {preview.summary?.manual_resolved || 0}</b> resueltas desde Seguimiento ·
                  <b> {preview.summary?.missing}</b> realmente no encontradas ·
                  <b> {preview.summary?.conflicts}</b> con conflicto de OT, equipo o plan ·
                  <b> {preview.summary?.blank_states}</b> sin estado.
                  {previewMode === "api" ? "Fuente: API Google Sheets" : `Archivo: ${preview.summary?.calendar_rows} filas.`}</p>
                {(preview.summary?.excluded_operation || 0) > 0 && (
                  <div className="v2-success" role="status">
                    Google Sheets confirma {preview.summary.excluded_operation}
                    {" "}OT como OPERACIÓN: no contarán como trabajos de mantenimiento
                    ni pasarán a su backlog. Permanecen en la programación histórica.
                    Cartera elegible: {preview.summary.eligible_programmed} OT.
                  </div>
                )}
                <p>H-H: {fmt(preview.summary?.hh_programmed,2)} programadas · {fmt(preview.summary?.hh_finalized,2)} finalizadas ·
                  {fmt(preview.summary?.hh_pending,2)} pendientes. Cumplimiento estimado: {fmt(preview.summary?.compliance_pct,1)}%.</p>
                {(preview.summary?.manual_resolved || 0) > 0 && (
                  <div className="v2-success" role="status" style={{ marginBottom: 12 }}>
                    <b>{preview.summary.manual_resolved} OT clasificadas manualmente en Seguimiento de programación.</b>{" "}
                    El cierre respetará esos estados aunque no aparezcan en el Excel.
                    {(preview.summary?.manual_discrepancies || 0) > 0 && (
                      <span> {preview.summary.manual_discrepancies} difieren del Excel; prevalece el estado manual.</span>
                    )}
                  </div>
                )}
                {noOtRows.length > 0 && (
                  <div className={unresolvedNoOtRows.length ? "v2-warning" : "v2-success"} role="status" style={{ marginBottom: 12 }}>
                    <b>{noOtRows.length} actividad(es) programada(s) no tienen OT.</b>{" "}
                    {unresolvedNoOtRows.length
                      ? "Abre “Ver resultado del cierre” y resuelve cada una: asigna la OT o define FINALIZADA, PENDIENTE o ANULADA."
                      : "Todas las actividades sin OT ya tienen una resolución definida para este cierre."}
                  </div>
                )}
                {conflictingRows.length > 0 && (
                  <div className="v2-error" role="alert" style={{ marginBottom: 12 }}>
                    El cierre está bloqueado por <b>{conflictingRows.length} OT con discrepancias reales</b>.
                    Marcar la casilla de backlog no resuelve conflictos de equipo, plan, duplicidad
                    ni estados vacíos. Revisa la tabla de abajo y corrige el archivo de origen.
                  </div>
                )}
                {missingRows.length > 0 && (
                  <label style={{ display:"block", marginBottom:12 }}>
                    <input type="checkbox" checked={acceptMissing}
                      onChange={e=>setAcceptMissing(e.target.checked)} />
                    He revisado las {missingRows.length} OT realmente ausentes y acepto conservarlas
                    como no encontradas en BACKLOG.
                  </label>
                )}
                {missingRows.length > 0 && !acceptMissing && conflictingRows.length === 0 && unresolvedNoOtRows.length === 0 && (
                  <div className="v2-warning" role="status">Para habilitar Confirmar cierre semanal, marca la casilla anterior.</div>
                )}
                {annulledWithoutComment.length > 0 && (
                  <div className="v2-warning" role="status" style={{ marginBottom: 12 }}>
                    Falta comentario obligatorio en {annulledWithoutComment.length} actividad(es) marcada(s) como ANULADA.
                  </div>
                )}
                {conflictingRows.length === 0 && unresolvedNoOtRows.length === 0 && annulledWithoutComment.length === 0 && (missingRows.length === 0 || acceptMissing) && (
                  <div className="v2-success" role="status">Conciliación revisada: puedes confirmar el cierre semanal.</div>
                )}
                <details className="v2-closure-result-details">
                  <summary>Ver resultado del cierre · {preview.rows?.length || 0} actividades</summary>
                  {problemRows.length > 0 && <div className="v2-error" style={{ marginTop:8 }}>
                    OT a revisar: {problemRows.map(row => row.numero_ot || "SIN OT").join(" · ")}
                  </div>}
                  <div className="v2-table-wrap"><table>
                    <thead><tr><th>OT programada</th><th>Equipo</th><th>Plan</th><th>H-H</th><th>Estado en {previewMode === "api" ? "API" : "Excel"}</th><th>Estado aplicado</th><th>Coincidencia</th><th>Definir actividad</th><th>Comentario</th><th>Resultado</th></tr></thead>
                    <tbody>{(preview.rows||[]).map((row,i)=>(
                      <tr key={i} style={row.finalizado === null && !row.anulado && !row.excluida_operacion ? { background: "rgba(234, 179, 8, 0.12)" } : undefined}>
                        <td><b>{row.numero_ot || "SIN OT"}</b></td><td>{row.activo}</td><td>{row.plan}</td>
                        <td>{fmt(row.hh,2)}</td>
                        <td>{row.estado_excel || (row.estado_manual ? "No figura en la fuente" : "NO ENCONTRADA")}</td>
                        <td>
                          <b>{row.estado_efectivo || "SIN IDENTIFICAR"}</b>
                          {row.origen_estado === "MANUAL" && <small>Asignada en Seguimiento · Manual</small>}
                        </td>
                        <td><b>{row.origen_estado === "MANUAL" ? "IDENTIFICADA MANUALMENTE" : row.coincidencia}</b>
                          {row.origen_estado === "MANUAL" && row.coincidencia_excel && (
                            <small>Conciliación Excel: {row.coincidencia_excel}</small>
                          )}
                          {row.alternativas_en_excel?.length > 0 && row.finalizado === null &&
                            <small>Excel: {row.alternativas_en_excel.map(a =>
                              [a.activo || "SIN EQUIPO", a.plan || "SIN PLAN", a.estado || "SIN ESTADO"].join(" / ")
                            ).join(" | ")}</small>}
                        </td>
                        <td>
                          {row.coincidencia === "SIN_NUMERO_OT" ? (
                            <div className="v2-no-ot-resolution">
                              <label>
                                <span>Asignar OT</span>
                                <input
                                  type="text"
                                  placeholder="OT-0000-26"
                                  value={manualResolutions[row.orden_mantenimiento_id]?.numero_ot || ""}
                                  onChange={(event) =>
                                    updateNoOtResolution(row.orden_mantenimiento_id, { numero_ot: event.target.value })
                                  }
                                />
                              </label>
                              <em>o</em>
                              <label>
                                <span>Definir estado</span>
                                <select
                                  value={manualResolutions[row.orden_mantenimiento_id]?.estado_manual || ""}
                                  onChange={(event) =>
                                    updateNoOtResolution(row.orden_mantenimiento_id, { estado_manual: event.target.value })
                                  }
                                >
                                  <option value="">Seleccionar...</option>
                                  <option value="FINALIZADA">FINALIZADA</option>
                                  <option value="PENDIENTE">PENDIENTE</option>
                                  <option value="ANULADA">ANULADA</option>
                                </select>
                              </label>
                            </div>
                          ) : "—"}
                        </td>
                        <td>
                          {row.coincidencia === "SIN_NUMERO_OT" ? (
                            <label className="v2-no-ot-comment">
                              <span>Comentario</span>
                              <textarea
                                rows="2"
                                maxLength="1000"
                                placeholder="Motivo obligatorio si anulas; opcional para cualquier otra observación."
                                value={manualResolutions[row.orden_mantenimiento_id]?.comentario || ""}
                                onChange={(event) =>
                                  updateNoOtResolution(row.orden_mantenimiento_id, { comentario: event.target.value })
                                }
                              />
                            </label>
                          ) : "—"}
                        </td>
                        <td>{
                          row.excluida_operacion
                            ? "EXCLUIDA · OPERACIÓN (GOOGLE SHEETS)"
                            : row.anulado || manualResolutions[row.orden_mantenimiento_id]?.estado_manual === "ANULADA"
                            ? "ANULADA · NO VA A BACKLOG"
                            : row.finalizado === true
                              ? "FINALIZADA"
                              : row.finalizado === false
                                ? "PENDIENTE → BACKLOG"
                                : row.coincidencia === "SIN_NUMERO_OT" && !unresolvedNoOtRows.some(item => item.orden_mantenimiento_id === row.orden_mantenimiento_id)
                                  ? "RESUELTA · LISTA PARA CIERRE"
                                  : "REVISAR"
                        }</td>
                      </tr>
                    ))}</tbody>
                  </table></div>
                </details>
              </div>
            )}
            {file && (
              <div className="v2-success">
                Archivo seleccionado: {file.name}
              </div>
            )}
            {error && <div className="v2-error">{error}</div>}
            {message && <div className="v2-success">{message}</div>}
          </section>

          {closure?.programming?.estado === "CERRADA" && (
            <details className="v2-closure-result-details v2-closure-stored-result">
              <summary>
                Ver resultado guardado del cierre · {rows.length} actividades
                {annulled ? ` · ${annulled} anulada(s)` : ""}
                {excludedOperation ? ` · ${excludedOperation} excluidas por OPERACIÓN` : ""}
              </summary>
              <div className="v2-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Origen</th><th>OT</th><th>Área</th><th>Equipo</th>
                      <th>Plan de trabajo</th><th>H-H</th><th>Estado cierre</th>
                      <th>Resultado</th><th>Comentario</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.programacion_item_id}>
                        <td>{r.origen_backlog ? <Badge tone="backlog">BACKLOG</Badge> : <Badge>PMP DEL MES</Badge>}</td>
                        <td>
                          <b>{r.numero_ot || "SIN ASIGNAR"}</b>
                          {!r.anulado && r.estado_cierre !== "EXCLUIDA_OPERACION"
                            && r.finalizado !== true && r.estado_cierre && (
                            <button type="button" className="v2-backlog-link" onClick={() => onOpenBacklog?.(r.orden_mantenimiento_id)}>
                              Ver en Backlog
                            </button>
                          )}
                        </td>
                        <td><Badge>{r.area_codigo || "—"}</Badge></td>
                        <td><b>{r.activo_codigo}</b><small>{r.activo_descripcion}</small></td>
                        <td><span className="v2-plan">{r.plan_trabajo || "—"}</span><small>{r.descripcion_grupo || ""}</small></td>
                        <td><b>{fmt(r.hh_programadas, 1)}</b></td>
                        <td>{r.estado_cierre || "SIN VERIFICAR"}</td>
                        <td>
                          {r.estado_cierre === "EXCLUIDA_OPERACION" ? (
                            <Badge>EXCLUIDA · OPERACIÓN</Badge>
                          ) : r.anulado ? (
                            <Badge>ANULADA</Badge>
                          ) : r.finalizado === true ? (
                            <Badge tone="ok">FINALIZADA</Badge>
                          ) : r.finalizado === false ? (
                            <Badge tone="warn">PENDIENTE → BACKLOG</Badge>
                          ) : r.estado_cierre ? (
                            <Badge tone="warn">NO ENCONTRADA → BACKLOG</Badge>
                          ) : (
                            <Badge>POR VERIFICAR</Badge>
                          )}
                        </td>
                        <td className="v2-closure-comment">{r.comentario_cierre || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {excludedOperation > 0 && (
                <div className="v2-closure-annulled-note">
                  {excludedOperation} OT excluidas por OPERACIÓN según Google Sheets.
                  No se consideran anuladas ni pendientes y no modifican la programación original.
                </div>
              )}
              {annulled > 0 && (
                <div className="v2-closure-annulled-note">
                  {annulled} actividad(es) anulada(s) · {fmt(hhAnnulled, 1)} H-H retiradas de la base de cumplimiento y del backlog.
                </div>
              )}
            </details>
          )}
        </>
      )}
    </div>
  );
}
