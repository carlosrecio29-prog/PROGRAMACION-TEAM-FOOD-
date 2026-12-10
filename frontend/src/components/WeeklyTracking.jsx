import { useEffect, useMemo, useState } from "react";
import { monthWeeks } from "../features/planning/monthWeeks.js";
import { outsideAreas, filterOutsideOrders } from "../features/planning/outsideOrderFilters.js";
import { summarizeWeeklyVersion, summarizeWeeklyVersionByArea, withdrawalHistory } from "../features/planning/weeklyVersionMetrics.js";
import {
  downloadV2WeekTrackingExcel,
  getV2Progress,
  getV2WeekProgramming,
  getV2WeekTracking,
  uploadV2WeekTracking,
  saveV2ManualTrackingStatus,
  getSheetSyncStatus,
  getWeeklyOutsideFinalizations,
  checkSheetSyncConnection,
  syncGoogleSheetNow,
} from "../api";
import Badge from "../shared/Badge";
import WeeklyReprogramming, { request as reprogrammingRequest } from "./WeeklyReprogramming";

const SPEC_NAMES = {
  MEC: "Mecánica",
  ELE: "Eléctrica",
  MET: "Metrología",
  SER: "Servicios",
};
const SPECS = ["MEC", "ELE", "MET", "SER"];
const UNPLANNED_ORIGIN_LABELS = {
  PMP_NO_PROGRAMADO: "PMP NO PROGRAMADO",
  BACKLOG_NO_PROGRAMADO: "BACKLOG NO PROGRAMADO",
  PROGRAMADA_OTRA_SEMANA: "PROGRAMADA OTRA SEMANA",
  EMERGENTE_NO_PLANIFICADA: "EMERGENTE / NO PLANIFICADA",
};

function unplannedOriginTone(origin) {
  if (origin === "BACKLOG_NO_PROGRAMADO") return "backlog";
  if (origin === "PROGRAMADA_OTRA_SEMANA") return "warn";
  if (origin === "EMERGENTE_NO_PLANIFICADA") return "stop";
  return undefined;
}

function number(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}
function fmt(value, decimals = 1) {
  return number(value).toLocaleString("es-CO", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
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

export default function WeeklyTracking({ year, month, weekIndex = 0, accessRole = "viewer", onOpenClosure, onChanged }) {
  const weeks = useMemo(() => monthWeeks(year, month), [year, month]);
  const [specialty, setSpecialty] = useState("MEC");
  const [programming, setProgramming] = useState(null);
  const [tracking, setTracking] = useState(null);
  const [file, setFile] = useState(null);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [areaFilter, setAreaFilter] = useState("");
  const [areaProgressFilter, setAreaProgressFilter] = useState("");
  const [search, setSearch] = useState("");
  const [outsideAreaFilter, setOutsideAreaFilter] = useState("");
  const [outsideSearch, setOutsideSearch] = useState("");
  const [downloading, setDownloading] = useState(false);
  const [showUnplanned, setShowUnplanned] = useState(false);
  const [reprogrammingOpenId, setReprogrammingOpenId] = useState(null);
  const [reprogrammingData, setReprogrammingData] = useState(null);
  const [reprogrammingError, setReprogrammingError] = useState("");
  const [reprogrammingBusy, setReprogrammingBusy] = useState(false);
  const [reprogrammingRevision, setReprogrammingRevision] = useState(0);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [planView, setPlanView] = useState({ id: null, original: true });
  const [withdraw, setWithdraw] = useState([]);
  const [include, setInclude] = useState([]);
  const [outComments, setOutComments] = useState({});
  const [inComments, setInComments] = useState({});
  const [generalComment, setGeneralComment] = useState("");
  const [confirmedAdjustment, setConfirmedAdjustment] = useState(false);
  const [monthlyProgress, setMonthlyProgress] = useState([]);
  const [savingManual, setSavingManual] = useState(null);
  const [sheetSync, setSheetSync] = useState(null);
  const [syncingSheet, setSyncingSheet] = useState(false);
  const [checkingSheet, setCheckingSheet] = useState(false);
  const [sheetProbe, setSheetProbe] = useState(null);
  const [weeklyOutside, setWeeklyOutside] = useState(null);
  const [weeklyOutsideLoading, setWeeklyOutsideLoading] = useState(false);
  const [weeklyOutsideError, setWeeklyOutsideError] = useState("");
  const [showAllWeeklyOutside, setShowAllWeeklyOutside] = useState(false);

  const week = weeks[Math.min(weekIndex, weeks.length - 1)] || weeks[0];

  async function loadMonthlyProgress() {
    try {
      const progress = await getV2Progress(year, month);
      setMonthlyProgress(progress?.monthly_progress_by_specialty || []);
    } catch {
      setMonthlyProgress([]);
    }
  }

  async function load() {
    if (!week) return;
    try {
      setLoading(true);
      setError("");
      const programmed = await getV2WeekProgramming(week.from, week.to, specialty);
      setProgramming(programmed);
      if (programmed?.programming?.id) {
        setTracking(await getV2WeekTracking(programmed.programming.id));
      } else {
        setTracking(null);
      }
    } catch (cause) {
      setError(cause.message || "No se pudo consultar el seguimiento semanal.");
      setProgramming(null);
      setTracking(null);
    } finally {
      setLoading(false);
    }
  }

  async function loadSheetSyncStatus() {
    if (accessRole !== "admin") {
      setSheetSync(null);
      return;
    }
    try {
      setSheetSync(await getSheetSyncStatus(year, month));
    } catch {
      setSheetSync({configurado: false, error: "No se pudo consultar el estado de la conexión."});
    }
  }

  useEffect(() => {
    setSheetProbe(null);
    loadMonthlyProgress();
  }, [year, month, accessRole]);

  // Mantener visible la comprobación más reciente incluso si la app permanece
  // abierta y una sincronización automática no genera una nueva fotografía.
  // No escribimos datos ni duplicamos el historial de avances.
  useEffect(() => {
    if (accessRole !== "admin") return;
    let active = true;
    let previousCompletedRunId = null;

    async function refreshStatus() {
      try {
        const status = await getSheetSyncStatus(year, month);
        if (!active) return;
        const completed = (status?.historial || []).find(row => row.estado === "COMPLETADA");
        const runId = completed?.id ?? null;
        const newCompletedSync = previousCompletedRunId !== null &&
          runId !== null && runId !== previousCompletedRunId;
        previousCompletedRunId = runId;
        setSheetSync(status);
        if (newCompletedSync) {
          await Promise.all([load(), loadMonthlyProgress()]);
        }
      } catch {
        if (active) setSheetSync(previous => previous || {
          configurado: false,
          error: "No fue posible comprobar la última sincronización.",
        });
      }
    }

    refreshStatus();
    const timer = setInterval(refreshStatus, 45000);
    return () => {active = false; clearInterval(timer);};
  }, [year, month, specialty, week?.from, week?.to, accessRole]);

  // A dated audit of source status changes for the selected operational week.
  // Never confuse the detection date with the actual date a technician worked.
  useEffect(() => {
    let cancelled = false;
    setWeeklyOutside(null);
    setWeeklyOutsideError("");
    setShowAllWeeklyOutside(false);
    if (accessRole !== "admin" || !week?.from || !week?.to ||
        year < 2026 || (year === 2026 && month < 11)) {
      setWeeklyOutsideLoading(false);
      return () => { cancelled = true; };
    }
    setWeeklyOutsideLoading(true);
    getWeeklyOutsideFinalizations(year, month, specialty, week.from, week.to)
      .then(result => { if (!cancelled) setWeeklyOutside(result); })
      .catch(cause => {
        if (!cancelled) setWeeklyOutsideError(
          cause.message || "No se pudieron consultar las OT finalizadas detectadas en esta semana."
        );
      })
      .finally(() => { if (!cancelled) setWeeklyOutsideLoading(false); });
    return () => { cancelled = true; };
  }, [year, month, specialty, week?.from, week?.to, accessRole, sheetSync?.ultima?.id]);

  async function checkSheetConnection() {
    try {
      setCheckingSheet(true);
      setSheetProbe(null);
      setError("");
      setMessage("");
      const result = await checkSheetSyncConnection(year, month);
      setSheetProbe(result);
      // If the selected week is from a past month, the singleton Apps Script
      // agent may report its December preflight. Don't label December's row
      // count as November's; the actual target month is validated on push.
      if (result.periodo_agente && result.periodo_agente !== result.periodo) {
        setMessage(
          `Agente Google conectado (comprobación general de ${result.periodo_agente}). ` +
          `El mes ${result.periodo} se verificará al sincronizar antes de cambiar ` +
          "órdenes o seguimientos. Los cierres anteriores permanecen protegidos."
        );
      } else {
        setMessage(`Agente Google conectado. BASE DE DATOS: ${number(result.filas)} filas, ${number(result.ots_unicas_validas)} OT únicas y ${number(result.conflictos)} conflictos. Comprobación sin modificar órdenes.`);
      }
    } catch (cause) {
      setSheetProbe({ok: false});
      setError(cause.message || "El agente de Google Apps Script no se ha conectado.");
    } finally {
      setCheckingSheet(false);
    }
  }

  async function syncSheets() {
    try {
      setSyncingSheet(true);
      setError("");
      setMessage("");
      const result = await syncGoogleSheetNow(year, month);
      await loadSheetSyncStatus();
      setSheetProbe(null);
      setMessage(
        `Solicitud #${result.solicitud_id} registrada. Google Apps Script enviará los datos del mes en su próxima revisión (aproximadamente cada 5 minutos). No se han modificado todavía las OT.`
      );
    } catch (cause) {
      setError(cause.message || "No se pudo sincronizar Google Sheets.");
      await loadSheetSyncStatus();
    } finally {
      setSyncingSheet(false);
    }
  }
  // Actualizar automáticamente el panel cuando Apps Script resuelva la solicitud.
  useEffect(() => {
    if (accessRole !== "admin" || sheetSync?.ultima_solicitud?.estado !== "PENDIENTE") return;
    let live = true;
    const timer = setInterval(async () => {
      try {
        const result = await getSheetSyncStatus(year, month);
        if (!live) return;
        setSheetSync(result);
        const request = result?.ultima_solicitud;
        if (request?.estado === "COMPLETADA") {
          await Promise.all([load(), loadMonthlyProgress(), onChanged?.()]);
          const changed = number(request.resumen?.estados_cambiados);
          const backlog = number(request.resumen?.backlog_conciliado);
          const weeksUpdated = number(request.resumen?.seguimientos_actualizados);
          const historic = number(request.resumen?.historicos_verificados);
          setMessage(
            changed === 0 && backlog === 0 && weeksUpdated === 0
              ? `Sincronización completada: ${number(request.resumen?.ots_validas)} OT revisadas sin cambios adicionales. Los cierres históricos siguen intactos.`
              : `Sincronización completada: ${number(request.resumen?.ots_validas)} OT del mes revisadas, ${historic} estados FINALIZADA consultados en meses anteriores, ${weeksUpdated} seguimientos semanales actualizados y ${changed} cambios al maestro del mes. Sin modificar cierres históricos.`
          );
        } else if (request?.estado === "ERROR") {
          setError(request.error_resumido || "La sincronización no pudo completarse.");
        }
      } catch {
        // Si falla el estado, la solicitud permanece en cola en el servidor.
      }
    }, 12000);
    return () => {live = false; clearInterval(timer);};
  }, [year, month, accessRole, sheetSync?.ultima_solicitud?.id, sheetSync?.ultima_solicitud?.estado]);

  useEffect(() => {
    setFile(null);
    setMessage("");
    setAreaFilter("");
    setAreaProgressFilter("");
    setSearch("");
    setOutsideAreaFilter("");
    setOutsideSearch("");
    setShowAllWeeklyOutside(false);
    setShowUnplanned(false);
    load();
  }, [week?.from, week?.to, specialty]);

  async function registerProgress() {
    const programmingId = programming?.programming?.id;
    if (!programmingId || !file) {
      setError("Selecciona una semana programada y la Lista de Calendario actualizada.");
      return;
    }
    try {
      setUploading(true);
      setError("");
      setMessage("");
      const result = await uploadV2WeekTracking(programmingId, file);
      setTracking(result);
      setFile(null);
      await Promise.all([
        loadMonthlyProgress(),
        onChanged?.(),
      ]);
      const saved = result.saved || {};
      setMessage(
        `Seguimiento actualizado sin cerrar la semana: ${number(saved.finalizadas)} OT programadas finalizadas · ${number(saved.no_programadas_nuevas)} nuevas fuera de la programación del corte · ${number(saved.pmp_backlog_finalizadas_detectadas_mes)} PMP/backlog verificados como finalizados en la Lista de Calendario, de los cuales ${number(saved.fuera_programacion_mes)} no estaban seleccionados en esta semana. Estas OT se apartan de próximas programaciones; el cierre semanal sigue siendo independiente.`,
      );
    } catch (cause) {
      setError(cause.message || "No se pudo registrar el avance semanal.");
    } finally {
      setUploading(false);
    }
  }

  const id = programming?.programming?.id;
  const closed = programming?.programming?.estado === "CERRADA";
  const latest = tracking?.latest;
  const lastCompletedSync = (sheetSync?.historial || []).find(row => row.estado === "COMPLETADA");
  const lastSourceCheckAt = lastCompletedSync?.terminado_en || lastCompletedSync?.iniciado_en;
  const snapshotAt = latest?.registrado_en;
  const checkedSinceLastChange = !closed && lastSourceCheckAt && snapshotAt &&
    new Date(lastSourceCheckAt).getTime() > new Date(snapshotAt).getTime();
  const originalProgrammed = latest ? number(latest.total_items) : number(tracking?.rows?.length, programming?.selected_ids?.length || 0);
  const originalFinalized = number(latest?.finalizados);
  const originalOtPct = number(latest?.avance_ot_pct);
  const liveRows = tracking?.rows || [];
  const adjustment = reprogrammingData?.programming?.id === id ? reprogrammingData : null;
  const adjustmentMode = accessRole === "admin" && !!id && reprogrammingOpenId === id && !closed;
  const canViewAdjustment = accessRole === "admin" && !!id;
  const showOriginalPlan = !canViewAdjustment || planView.id !== id || planView.original;
  const setShowOriginalPlan = original => setPlanView({ id, original });
  const viewingAdjusted = canViewAdjustment && !showOriginalPlan;
  // Load saved changes for both versions so withdrawal history is always visible.
  const needsAdjustment = canViewAdjustment;
  const eligibleOut = new Set((adjustment?.retiros || []).map(r => Number(r.programacion_item_id)));
  const eligibleIn = new Set((adjustment?.incorporaciones || []).map(r => String(r.numero_ot).trim().toUpperCase()));
  const appliedIn = new Set((adjustment?.ajustada || []).filter(r => r.ajuste === "INCORPORADA FUERA DE PROGRAMACIÓN").map(r => String(r.numero_ot).trim().toUpperCase()));
  const keyOT = value => String(value || "").trim().toUpperCase();
  const operationChanges = closed ? [] : (tracking?.excluidas_por_operacion || []);
  const excludedOperationOTs = new Set(operationChanges.map(row => keyOT(row.numero_ot)));
  // La consulta de la versión ajustada no depende del modo de edición.
  // Si todavía no está disponible, no presentar la original como si fuera ajustada.
  const tableRows = viewingAdjusted
    ? (adjustment?.ajustada || []).filter(row => !excludedOperationOTs.has(keyOT(row.numero_ot)))
    : liveRows;
  const adjustedMetrics = useMemo(() => viewingAdjusted && adjustment ? summarizeWeeklyVersion(tableRows) : null, [viewingAdjusted, adjustment, tableRows]);
  const adjustedLoading = viewingAdjusted && !adjustment;
  const programmed = viewingAdjusted ? adjustedMetrics?.programadas ?? null : originalProgrammed;
  const finalized = viewingAdjusted ? adjustedMetrics?.finalizadas ?? null : originalFinalized;
  const remaining = viewingAdjusted ? adjustedMetrics?.pendientes ?? null : number(latest?.pendientes);
  const unmatched = viewingAdjusted ? adjustedMetrics?.sin_coincidencia ?? null : number(latest?.sin_coincidencia);
  const otPct = viewingAdjusted ? adjustedMetrics?.avance_ot_pct ?? null : originalOtPct;
  const hhPct = viewingAdjusted ? adjustedMetrics?.avance_hh_pct ?? null : number(latest?.avance_hh_pct);
  const hhTotal = viewingAdjusted ? adjustedMetrics?.hh_programadas ?? null : number(latest?.hh_programadas);
  const hhDone = viewingAdjusted ? adjustedMetrics?.hh_finalizadas ?? null : number(latest?.hh_finalizadas);
  const weeklyProgress = otPct == null ? null : Math.max(0, Math.min(100, otPct));
  const weeklyHhProgress = hhPct == null ? null : Math.max(0, Math.min(100, hhPct));
  const displayPct = v => v == null ? "—" : fmt(v)+"%";
  const displayCount = v => v == null ? "—" : v;
  const displayHH = (v,missing=0) => v == null ? "—" : fmt(v)+(missing ? " (parcial)" : "");
  const withdrawals = withdrawalHistory(adjustment);
  useEffect(() => {
    let active = true;
    setReprogrammingData(null); setReprogrammingError("");
    if (needsAdjustment) {
      reprogrammingRequest(id).then(result => { if (active) setReprogrammingData(result); })
        .catch(e => { if (active) setReprogrammingError(e.message); });
    }
    return () => { active = false; };
  }, [id, needsAdjustment, tracking, reprogrammingRevision]);
  useEffect(() => {
    setWithdraw([]); setInclude([]); setOutComments({}); setInComments({});
    setGeneralComment(""); setConfirmedAdjustment(false); setHistoryOpen(false);
  }, [id, reprogrammingOpenId]);
  function toggleWithdrawal(row) {
    const key = Number(row.programacion_item_id);
    setWithdraw(prev => prev.includes(key) ? prev.filter(v => v !== key) : [...prev,key]);
    setConfirmedAdjustment(false);
  }
  function toggleInclusion(row) {
    const key = keyOT(row.numero_ot);
    setInclude(prev => prev.includes(key) ? prev.filter(v => v !== key) : [...prev,key]);
    setConfirmedAdjustment(false);
  }
  const batchReady = !!adjustment && withdraw.length > 0 && withdraw.length === include.length &&
    withdraw.length <= 200 && withdraw.every((v,i) => eligibleOut.has(v) && eligibleIn.has(include[i]) &&
      (generalComment.trim() || (outComments[v] || "").trim() || (inComments[include[i]] || "").trim()));
  async function saveAdjustmentBatch() {
    if (!batchReady || !confirmedAdjustment || reprogrammingBusy) return;
    setReprogrammingBusy(true); setReprogrammingError("");
    try {
      const pairs = withdraw.map((v,i) => ({item_id:v, numero_ot:include[i],
        comentario_retiro:(outComments[v] || "").trim(), comentario_incorporacion:(inComments[include[i]] || "").trim()}));
      const result = await reprogrammingRequest(id, {pairs, comentario_general:generalComment.trim(), confirmado:true}, "batch");
      setReprogrammingData(result); setWithdraw([]); setInclude([]); setOutComments({}); setInComments({});
      setGeneralComment(""); setConfirmedAdjustment(false); setShowOriginalPlan(false);
      setMessage("Sustituciones guardadas. La programación original permanece intacta.");
      setReprogrammingRevision(v => v + 1);
    } catch (e) { setReprogrammingError(e.message); }
    finally { setReprogrammingBusy(false); }
  }
  function outsideCell(row) {
    const key = keyOT(row.numero_ot);
    return <td className="tf-reprogram-cell">{appliedIn.has(key) ? <Badge tone="ok">Incorporada al ajuste</Badge> : <>
      <label className={"tf-reprogram-pick add"+(include.includes(key)?" selected":"")}><input type="checkbox" checked={include.includes(key)} disabled={reprogrammingBusy || !eligibleIn.has(key)} onChange={() => toggleInclusion(row)}/> Añadir</label>
      {include.includes(key) && <textarea className="tf-reprogram-row-note" aria-label={"Comentario incorporación " + key} maxLength={300} value={inComments[key] || ""} onChange={e => setInComments(prev => ({...prev,[key]:e.target.value}))} placeholder="Comentario opcional por OT" rows={2}/>}
    </>}</td>;
  }
  const unplanned = tracking?.unplanned || {};
  const unplannedSummary = unplanned.summary || {};
  const monthlyVerified = tracking?.monthly_verified || {};
  const unplannedRows = unplanned.rows || [];
  // Desde noviembre 2026 el historial de primeras detecciones de FINALIZADA
  // es la única fuente de verdad del contador visible al lado de la tabla.
  // El contador legado sigue existiendo solo para meses sin auditoría.
  const useAuditedOutside = accessRole === "admin" &&
    (year > 2026 || (year === 2026 && month >= 11));
  const outsideRows = useAuditedOutside ? (weeklyOutside?.rows || []) : unplannedRows;
  const outsideAreaOptions = useMemo(()=>outsideAreas(outsideRows),[outsideRows]);
  const filteredOutsideRows = useMemo(()=>filterOutsideOrders(outsideRows,outsideAreaFilter,outsideSearch),[outsideRows,outsideAreaFilter,outsideSearch]);
  const visibleOutsideRows = useAuditedOutside && !showAllWeeklyOutside ? filteredOutsideRows.slice(0,20) : filteredOutsideRows;
  const outsideFilters = (
    <div className="weekly-tracking-filters" role="group" aria-label="Filtros de OT fuera de programación">
      <label><span>Área</span>
        <select value={outsideAreaFilter} onChange={e=>setOutsideAreaFilter(e.target.value)}>
          <option value="">Todas las áreas</option>
          {outsideAreaOptions.map(([code,name])=><option key={code} value={code}>{code}{name ? ` · ${name}` : ""}</option>)}
        </select>
      </label>
      <label className="search"><span>Buscar</span>
        <input value={outsideSearch} onChange={e=>setOutsideSearch(e.target.value)} placeholder="OT, equipo o plan..."/>
      </label>
      <div className="weekly-tracking-visible"><span>Visibles</span>
        <b>{visibleOutsideRows.length} / {outsideRows.length}</b>
        {filteredOutsideRows.length !== outsideRows.length && <small>{filteredOutsideRows.length} coincidencias</small>}
      </div>
      {(outsideAreaFilter || outsideSearch) && <button type="button" className="tf-reprogram-button" onClick={()=>{setOutsideAreaFilter("");setOutsideSearch("");}}>Limpiar filtros</button>}
    </div>
  );
  const outsideToggleCount = useAuditedOutside
    ? weeklyOutsideLoading ? "Consultando..."
      : weeklyOutsideError ? "Error"
      : weeklyOutside ? number(weeklyOutside.total)
      : "—"
    : number(unplannedSummary.total);
  const areaProgressRows = viewingAdjusted ? (adjustment ? summarizeWeeklyVersionByArea(tableRows) : []) : tracking?.by_area || [];
  const selectedAreaProgress = (
    areaProgressRows.find((row) => String(row.area_codigo || "") === areaProgressFilter)
    || areaProgressRows[0]
    || null
  );
  const areas = useMemo(() => {
    const unique = new Map();
    tableRows.forEach((row) => {
      const code = row.area_codigo || "SIN ÁREA";
      if (!unique.has(code)) unique.set(code, row.area_nombre || "");
    });
    return [...unique.entries()].sort((a, b) => String(a[0]).localeCompare(String(b[0])));
  }, [tableRows]);
  const visibleRows = useMemo(() => {
    const term = search.trim().toLowerCase();
    return tableRows.filter((row) => {
      if (areaFilter && String(row.area_codigo || "") !== areaFilter) return false;
      if (!term) return true;
      return [
        row.numero_ot, row.area_codigo, row.area_nombre,
        row.activo_codigo, row.activo_descripcion,
        row.plan_trabajo, row.descripcion_grupo, row.estado_calendario,
      ].some((value) => String(value || "").toLowerCase().includes(term));
    });
  }, [tableRows, areaFilter, search]);

  async function saveManualStatus(row, estado) {
    const comentario = estado === "ANULADA" ? window.prompt("Motivo de la anulación:") : "";
    if (estado === "ANULADA" && !comentario?.trim()) return;
    try {
      setSavingManual(row.programacion_item_id);
      setTracking(await saveV2ManualTrackingStatus(id, row.programacion_item_id, { estado, comentario }));
      await Promise.all([loadMonthlyProgress(), onChanged?.()]);
    } catch (cause) { setError(cause.message || "No se pudo guardar el estado manual."); }
    finally { setSavingManual(null); }
  }
  async function downloadTracking(version = "original") {
    if (!id) return;
    try {
      setDownloading(true);
      setError("");
      await downloadV2WeekTrackingExcel(id, version === "general" ? "" : areaFilter, version);
    } catch (cause) {
      setError(cause.message || "No se pudo descargar el Excel de seguimiento.");
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="v2-stack weekly-tracking">
      <section className="v2-panel weekly-tracking-month-progress">
        <div className="v2-section-head">
          <div>
            <span className="v2-kicker">AVANCE MENSUAL POR ESPECIALIDAD</span>
            <h3>Estado acumulado del mes mientras haces seguimiento semanal</h3>
            <p>
              Universo del PMP y backlog del mes. Se contabilizan OT únicas finalizadas según
              los cierres y BASE DE DATOS, incluidas las verificadas después de cerrar una
              semana, sin cambiar ese cierre. Las H-H son horas planeadas asociadas a las OT,
              no horas reales medidas de ejecución.
            </p>
          </div>
        </div>
        <div className="weekly-tracking-month-progress-grid">
          {monthlyProgress.map((row) => {
            const progress = Math.max(0, Math.min(100, number(row.progress_ot_pct)));
            const hhProgress = Math.max(0, Math.min(100, number(row.progress_hh_pct)));
            return (
              <article className="weekly-tracking-month-progress-card" key={row.especialidad}>
                <div className="weekly-tracking-month-rings">
                  <div className="weekly-tracking-month-ring" style={{ "--progress": progress + "%" }}>
                    <div>
                      <strong>{fmt(row.progress_ot_pct)}%</strong>
                      <span>avance OT</span>
                    </div>
                  </div>
                  <div className="weekly-tracking-month-hh-ring" style={{ "--hh-progress": hhProgress + "%" }}>
                    <b>{fmt(row.progress_hh_pct)}%</b>
                    <small>H-H</small>
                  </div>
                </div>
                <div className="weekly-tracking-month-copy">
                  <span>{row.name || SPEC_NAMES[row.especialidad] || row.especialidad}</span>
                  <h4><b>{number(row.completed_ot)}</b> de {number(row.total_ot)} OT</h4>
                  <p><b>{fmt(row.completed_hh)}</b> de {fmt(row.total_hh)} H-H</p>
                  <small>
                    {number(row.scheduled_completed)} finalizadas programadas · {number(row.unplanned_completed) + number(row.source_completed)} finalizadas fuera de programación (incluye Google Sheets)
                  </small>
                </div>
              </article>
            );
          })}
          {!monthlyProgress.length && (
            <div className="v2-empty weekly-tracking-month-progress-empty">
              Aún no hay datos mensuales disponibles para mostrar.
            </div>
          )}
        </div>
      </section>

      <section className="v2-panel weekly-tracking-upload">
        <div>
          <span className="v2-kicker">SINCRONIZACIÓN DIARIA · SOLO LECTURA</span>
          <h3>Google Apps Script · BASE DE DATOS</h3>
          <p>Google Apps Script envía las órdenes a CEK Global MTTO: una actualización diaria alrededor de las 6:00 a. m. (Colombia) y revisión de solicitudes manuales cada 5 minutos. No se requiere que Vercel acceda a Google.</p>
          {programming?.programming?.estado === "GUARDADA" && (
            <p className="v2-success">
              Semana sin cierre formal: puedes solicitar nuevas sincronizaciones
              aunque hayan pasado las fechas del corte o haya cambiado el mes.
              Al confirmar el cierre, la programación y su historial quedan protegidos.
            </p>
          )}
          <small>
            {sheetSync?.ultima
              ? `Último intento: ${when(sheetSync.ultima.terminado_en)} · ${sheetSync.ultima.estado} · ${number(sheetSync.ultima.ots_validas)} OT revisadas · ${number(sheetSync.ultima.estados_cambiados)} cambios · ${number(sheetSync.ultima.conflictos)} conflictos`
              : "Sin sincronizaciones registradas para este mes."}
          </small>
          {accessRole === "admin" && sheetSync?.configurado && !sheetSync?.agente_activo && (
            <p className="v2-warning">
              {sheetSync?.agente_ultimo_contacto
                ? `El agente de Google ya se conectó anteriormente, pero lleva más de 20 minutos sin enviar señales. Último contacto: ${when(sheetSync.agente_ultimo_contacto)}. Revisa Apps Script → Ejecuciones y Activadores. Si falta o falla el activador de cinco minutos, ejecuta cekActivarSincronizacion una vez desde el editor.`
                : "Todavía no hay un contacto registrado del agente de Google. En Apps Script ejecuta cekActivarSincronizacion una sola vez y revisa Ejecuciones."}
              {" "}Las sincronizaciones anteriores permanecen guardadas.
            </p>
          )}
          {accessRole === "admin" && !sheetSync?.configurado && (
            <p className="v2-warning">Falta SHEET_SYNC_SECRET en Vercel Production. Usa la misma clave privada configurada en Propiedades del script.</p>
          )}
          {sheetSync?.ultima_solicitud?.estado === "PENDIENTE" && (
            <p className="v2-warning">Solicitud #{sheetSync.ultima_solicitud.id} pendiente. Apps Script la procesará en su próxima revisión; puedes permanecer en esta pantalla.</p>
          )}
          {sheetSync?.ultima_solicitud?.estado === "ERROR" && (
            <p className="v2-warning">La última solicitud falló: {sheetSync.ultima_solicitud.error_resumido || "revisa el registro de Apps Script"}.</p>
          )}
        </div>
        {accessRole === "admin" ? (
          <div className="weekly-tracking-upload-actions">
            <button type="button" disabled={checkingSheet || syncingSheet || !sheetSync?.configurado}
              onClick={checkSheetConnection}>
              {checkingSheet ? "Comprobando agente..." : "Comprobar agente (sin modificar)"}
            </button>
            <button type="button" className="v2-primary"
              disabled={syncingSheet || checkingSheet || !sheetSync?.configurado || !sheetProbe?.ok || sheetSync?.ultima_solicitud?.estado === "PENDIENTE"}
              title={!sheetProbe?.ok ? "Primero comprueba el agente sin modificar las órdenes" : "Registra una solicitud; Apps Script enviará las OT en 5 minutos"}
              onClick={syncSheets}>
              {syncingSheet ? "Sincronizando cuatro especialidades..." : "Sincronizar ahora"}
            </button>
          </div>
        ) : (
          <small>La verificación y la sincronización solo están disponibles para el administrador.</small>
        )}
      </section>

      {!id && !loading && (
        <section className="v2-panel v2-alert-panel">
          <span className="v2-kicker">SIN PROGRAMACIÓN</span>
          <h3>No hay actividades guardadas para hacer seguimiento</h3>
          <p>Primero guarda la Programación semanal de {SPEC_NAMES[specialty]}.</p>
        </section>
      )}

      {id && (
        <>
          {!closed && (
            <section className="v2-panel weekly-tracking-upload">
              <div>
                <span className="v2-kicker">NUEVA FOTOGRAFÍA DE AVANCE</span>
                <h3>Cargar Lista de Calendario actualizada</h3>
              </div>
              <div className="weekly-tracking-upload-actions">
                <input
                  type="file"
                  accept=".xlsx"
                  onChange={(event) => setFile(event.target.files?.[0] || null)}
                />
                <button
                  type="button"
                  className="v2-primary"
                  disabled={!file || uploading}
                  onClick={registerProgress}
                >
                  {uploading ? "Analizando..." : "Registrar avance"}
                </button>
              </div>
            </section>
          )}

          {error && <div className="v2-error">{error}</div>}
          {message && <div className="v2-success">{message}</div>}
          {operationChanges.length > 0 && (
            <div className="v2-success" role="status">
              {operationChanges.length} OT retiradas de la programación activa por cambio del plan de trabajo a OPERACIÓN: {operationChanges.map(row => row.numero_ot).join(" · ")}.
            </div>
          )}

          <section className="weekly-tracking-overview">
            <article className="weekly-tracking-selected-progress">
              <div className="weekly-tracking-selected-progress-copy">
                <span>AVANCE DE ESTA PROGRAMACIÓN · {viewingAdjusted ? "AJUSTADA" : "ORIGINAL"}</span>
                <h4>{SPEC_NAMES[specialty]} · {week?.label || "Semana seleccionada"}</h4>
                <label className="weekly-tracking-specialty-select">
                  <span>Especialidad</span>
                  <select value={specialty} onChange={(event) => setSpecialty(event.target.value)}>
                    {SPECS.map((code) => <option value={code} key={code}>{code} · {SPEC_NAMES[code]}</option>)}
                  </select>
                </label>
                <small>{displayCount(finalized)} finalizadas · {displayCount(remaining)} pendientes · {displayCount(unmatched)} sin validar{viewingAdjusted && adjustedMetrics?.anuladas > 0 ? ` · ${adjustedMetrics.anuladas} anuladas` : ""}</small>
              </div>
              <div className="weekly-tracking-selected-progress-bars">
                <div className="weekly-tracking-selected-progress-bar" aria-label={`Avance semanal ${displayPct(weeklyProgress)}`}>
                  <div style={{ width: `${weeklyProgress ?? 0}%` }} />
                </div>
                <div className="weekly-tracking-selected-hh-bar" aria-label={`Avance semanal H-H ${displayPct(weeklyHhProgress)}`}>
                  <span>H-H</span><div><i style={{ width: `${weeklyHhProgress ?? 0}%` }} /></div><b>{displayPct(weeklyHhProgress)}</b>
                </div>
              </div>
              <div className="weekly-tracking-selected-progress-value">
                <b>{displayPct(weeklyProgress)}</b>
                <small>{displayHH(hhDone,adjustedMetrics?.hh_finalizadas_sin_dato)} / {displayHH(hhTotal,adjustedMetrics?.hh_sin_dato)} H-H</small>
                {viewingAdjusted && adjustedMetrics?.hh_sin_dato > 0 && <small className="tf-version-hh-warning">{adjustedMetrics.hh_sin_dato} OT sin H-H · porcentaje no calculable</small>}
              </div>
            </article>
            <section className="weekly-tracking-kpis">
              <article><span>OT programadas</span><b>{displayCount(programmed)}</b><small>{viewingAdjusted ? "alcance ajustado" : "alcance original"}</small></article>
              <article className="ok"><span>Finalizadas</span><b>{displayCount(finalized)}</b><small>{displayPct(otPct)} de cumplimiento</small></article>
              <article className="pending"><span>Pendientes</span><b>{displayCount(remaining)}</b><small>requieren seguimiento</small></article>
              <article><span>Última carga</span><b className="tracking-date">{latest ? when(latest.registrado_en) : "—"}</b><small>{latest?.archivo_nombre || "Aún sin carga"}</small></article>
            </section>
          </section>

          <section className="v2-panel weekly-tracking-board">
            <div className="v2-section-head weekly-tracking-board-head">
              <div>
                <span className="v2-kicker">PROGRAMACIÓN EN SEGUIMIENTO</span>
                <h3>Programación de la semana</h3>
                <p>Las OT finalizadas permanecen visibles y se tachan automáticamente. Las pendientes continúan activas para seguimiento.</p>
              </div>
              <div className="weekly-tracking-board-actions">
                <Badge tone="ok">{viewingAdjusted && !adjustment ? "Consultando…" : `${tableRows.filter((row) => row.finalizado === true).length} tachadas`}</Badge>
                <button
                  type="button"
                  className={showUnplanned ? "unplanned-toggle active" : "unplanned-toggle"}
                  aria-expanded={showUnplanned}
                  onClick={() => setShowUnplanned((value) => !value)}
                >
                  {showUnplanned ? "Ocultar OT fuera de programación" : "Ver OT fuera de programación"} · {outsideToggleCount}
                </button>
                {accessRole === "admin" && id && (
                  <button type="button" className={"tf-reprogram-toggle"+(reprogrammingOpenId === id?" active":"")} aria-expanded={reprogrammingOpenId === id}
                    onClick={() => { const next = reprogrammingOpenId === id ? null : id; setReprogrammingOpenId(next); if (next && !closed) {setShowOriginalPlan(false); setShowUnplanned(true); setShowAllWeeklyOutside(true);} }}>
                    {reprogrammingOpenId === id ? "Ocultar reprogramación" : closed ? "Ver reprogramación" : "Reprogramar semana"}
                  </button>
                )}
                <button type="button" onClick={()=>downloadTracking("original")} disabled={downloading}>
                  {downloading ? "Generando..." : "Excel original"}
                </button>
                {canViewAdjustment && <>
                  <button type="button" onClick={()=>downloadTracking("ajustada")} disabled={downloading}>Excel ajustado</button>
                  <button type="button" className="tf-export-general" onClick={()=>downloadTracking("general")} disabled={downloading} title="Resumen visual de la especialidad y semana, todas las áreas, sin listado de OT">Informe general</button>
                </>}
              </div>
            </div>

            {canViewAdjustment && (
              <div className="tf-plan-view-bar">
                <div className="tf-plan-view-copy">
                  <span className="v2-kicker">VERSIÓN DE LA PROGRAMACIÓN</span>
                  <strong>{viewingAdjusted ? "Programación ajustada" : "Programación original"}</strong>
                  <small>{viewingAdjusted ? "Incluye las sustituciones guardadas. Los indicadores semanales de esta pantalla cambian; los cierres e indicadores mensuales conservan sus datos. Descarga el Excel original, ajustado o el informe general con los botones superiores." : "Selección inicial de la semana · sin aplicar sustituciones."}</small>
                </div>
                <div className="tf-reprogram-switch tf-plan-view-switch" role="group" aria-label="Consultar versión de programación">
                  <button type="button" aria-pressed={showOriginalPlan} className={showOriginalPlan?"active":""} onClick={()=>setShowOriginalPlan(true)}>Original</button>
                  <button type="button" aria-pressed={viewingAdjusted} className={viewingAdjusted?"active":""} onClick={()=>setShowOriginalPlan(false)}>Ajustada</button>
                </div>
              </div>
            )}
            {viewingAdjusted && !adjustment && reprogrammingOpenId !== id && (
              <div className={reprogrammingError?"tf-reprogram-alert":"tf-reprogram-hint"} role="status">
                {reprogrammingError || "Consultando la programación ajustada…"}
                {reprogrammingError && <button type="button" className="tf-plan-retry" onClick={()=>setReprogrammingRevision(v=>v+1)}>Reintentar</button>}
              </div>
            )}
            {viewingAdjusted && adjustment && reprogrammingOpenId !== id && (
              <div className="tf-plan-view-summary">
                <span><b>{adjustment.original_resumen.cumplimiento_ot == null ? "—" : fmt(adjustment.original_resumen.cumplimiento_ot)+"%"}</b> Original</span>
                <span><b>{displayPct(otPct)}</b> Ajustada</span>
                <span><b>{appliedIn.size}</b> OT incorporadas al ajuste</span>
                {!!adjustment.conflictos.length && <small>Hay ajustes que requieren revisión en el historial.</small>}
              </div>
            )}
            {accessRole === "admin" && id && reprogrammingOpenId === id && (
              <section className="v2-panel tf-reprogram-panel" aria-label="Reprogramación semanal">
                <header className="tf-reprogram-header">
                  <div className="tf-reprogram-heading">
                    <span className="tf-reprogram-symbol" aria-hidden="true">⇄</span>
                    <div><span className="v2-kicker">GESTIÓN DE CAMBIOS · SEGUIMIENTO SEMANAL</span>
                      <h3>{closed ? "Reprogramación semanal" : "Reprogramar semana"}</h3>
                      <p>Selecciona las OT que salen y las que entran directamente en las tablas.</p>
                    </div>
                  </div>
                  <div className="tf-reprogram-header-actions">
                    <Badge tone={closed ? undefined : "ok"}>{closed ? "SOLO LECTURA" : "MODO REPROGRAMACIÓN"}</Badge>
                    <button type="button" className="tf-reprogram-button" aria-expanded={historyOpen} onClick={()=>setHistoryOpen(v=>!v)}>{historyOpen ? "Ocultar historial" : "Historial y reincorporación"}</button>
                  </div>
                </header>
                {reprogrammingError && <p className="tf-reprogram-alert" role="alert">{reprogrammingError}</p>}
                {!adjustment && !reprogrammingError && <p className="tf-reprogram-hint">Consultando ajustes…</p>}
                <div className="tf-reprogram-kpis">
                  <article className="tf-reprogram-kpi original">
                    <span>Cumplimiento original</span>
                    <strong>{adjustment?.original_resumen.cumplimiento_ot == null ? "—" : fmt(adjustment.original_resumen.cumplimiento_ot)+"%"}</strong>
                    <div className="tf-reprogram-meter"><i style={{width: Math.max(0,Math.min(100,adjustment?.original_resumen.cumplimiento_ot || 0))+"%"}}/></div>
                    <small>Plan oficial · sin modificaciones</small>
                  </article>
                  <article className="tf-reprogram-kpi adjusted">
                    <span>Cumplimiento ajustado</span>
                    <strong>{adjustment?.ajustada_resumen.cumplimiento_ot == null ? "—" : fmt(adjustment.ajustada_resumen.cumplimiento_ot)+"%"}</strong>
                    <div className="tf-reprogram-meter"><i style={{width: Math.max(0,Math.min(100,adjustment?.ajustada_resumen.cumplimiento_ot || 0))+"%"}}/></div>
                    <small>Conciliación guardada</small>
                  </article>
                  {adjustmentMode && <>
                    <article className="tf-reprogram-kpi remove"><span>OT a retirar</span><strong>{withdraw.length}<em>OT</em></strong><small>Seleccionadas en programación</small></article>
                    <article className="tf-reprogram-kpi add"><span>OT a incorporar</span><strong>{include.length}<em>OT</em></strong><small>Seleccionadas fuera de programación</small></article>
                  </>}
                </div>
                {adjustment && !!adjustment.conflictos.length && <p className="tf-reprogram-alert">Hay ajustes que requieren revisión en el historial.</p>}
                {adjustmentMode && <>
                  <div className="tf-reprogram-toolbar">
                    <div className="tf-reprogram-steps"><span><b>1</b> Retirar pendientes</span><span><b>2</b> Incorporar finalizadas</span><span><b>3</b> Justificar y guardar</span></div>
                    <small>Usa el selector superior para consultar la versión original o ajustada.</small>
                  </div>
                  <div className="tf-reprogram-editor">
                    <label className="tf-reprogram-field"><span>Comentario general <small>Opcional si justificas cada sustitución</small></span>
                      <textarea maxLength={300} rows={3} value={generalComment} onChange={e=>setGeneralComment(e.target.value)} placeholder="Escribe el motivo común para los cambios seleccionados…"/>
                      <small className="tf-reprogram-char">{generalComment.length}/300</small>
                    </label>
                    <div className="tf-reprogram-confirm">
                      <span className="tf-reprogram-field-title">Validación del ajuste</span>
                      <p className={"tf-reprogram-balance "+(withdraw.length!==include.length?"unequal":withdraw.length>0?"equal":"")}>{withdraw.length!==include.length ? "Selecciona la misma cantidad de OT para retirar e incorporar." : withdraw.length>0 ? "Cantidades equilibradas · "+withdraw.length+" sustitución(es)." : "Aún no hay órdenes seleccionadas."}</p>
                      <label className="tf-reprogram-check"><input type="checkbox" checked={confirmedAdjustment} onChange={e=>setConfirmedAdjustment(e.target.checked)}/><span>Confirmo que las OT incorporadas se ejecutaron en este corte.</span></label>
                      <small>Los indicadores semanales muestran la versión seleccionada. El cierre oficial se conserva.</small>
                    </div>
                  </div>
                  {withdraw.length > 0 && <div className="tf-reprogram-pairs"><span>Correspondencia de sustituciones · por orden de selección</span><div>{withdraw.map((v,i) => <div className="tf-reprogram-pair" key={v}><b>{adjustment?.retiros.find(r=>Number(r.programacion_item_id)===v)?.numero_ot || v}</b><span aria-hidden="true">→</span><b>{include[i] || "Por seleccionar"}</b></div>)}</div></div>}
                  <footer className="tf-reprogram-footer">
                    <div><b>{withdraw.length} retiro(s) · {include.length} incorporación(es)</b><small>Los cambios solo se registran al guardar.</small></div>
                    <div className="tf-reprogram-footer-actions">
                      <button type="button" className="tf-reprogram-button" disabled={reprogrammingBusy} onClick={()=>{setWithdraw([]);setInclude([]);setOutComments({});setInComments({});setGeneralComment("");setConfirmedAdjustment(false);}}>Limpiar selección</button>
                      <button type="button" className="tf-reprogram-button primary" disabled={!batchReady || !confirmedAdjustment || reprogrammingBusy} onClick={saveAdjustmentBatch}>{reprogrammingBusy ? "Guardando…" : "Guardar sustituciones"}</button>
                    </div>
                  </footer>
                </>}
                {historyOpen && <WeeklyReprogramming key={id + ":" + reprogrammingRevision} programmingId={id} closed={closed} refreshKey={latest?.id} historyOnly onChanged={()=>setReprogrammingRevision(v=>v+1)}/>}
              </section>
            )}
            {(showUnplanned || adjustmentMode) && useAuditedOutside && (
              <section className="v2-panel weekly-tracking-unplanned weekly-tracking-unplanned-inline" aria-label="Finalizaciones fuera de programación detectadas en la semana seleccionada">
              <div className="v2-section-head">
                <div>
                  <span className="v2-kicker">SEGUIMIENTO SEMANAL · OT NO PROGRAMADAS</span>
                  <h3>Finalizadas fuera de programación · Semana {week?.weekNumber || "de transición"}</h3>
                </div>
              </div>
              {weeklyOutsideLoading ? (
                <p className="v2-empty">Revisando las finalizaciones detectadas durante esta semana…</p>
              ) : weeklyOutsideError ? (
                <p className="v2-warning">{weeklyOutsideError}</p>
              ) : weeklyOutside ? (
                <>
                  <div className="weekly-tracking-unplanned-kpis">
                    <article className="ok">
                      <span>OT finalizadas fuera de la programación de esta semana</span>
                      <b>{number(weeklyOutside.total)}</b>
                      <small>Detectadas durante la semana y hasta su cierre formal</small>
                    </article>
                  </div>
                  {outsideFilters}
                  <div className="v2-table-wrap weekly-tracking-unplanned-table">
                    <table>
                      <thead>
                        <tr>
                          <th>OT</th>
                          {adjustmentMode && <th>Incorporar / comentario</th>}
                          <th>Detección en sincronización</th>
                          <th>¿Fue programada alguna vez?</th>
                          <th>Área</th>
                          <th>Equipo</th>
                          <th>Plan de trabajo</th>
                        </tr>
                      </thead>
                      <tbody>
                        {visibleOutsideRows.map(item => (
                          <tr key={item.numero_ot}>
                            <td><b>{item.numero_ot}</b>{viewingAdjusted && !adjustmentMode && appliedIn.has(keyOT(item.numero_ot)) && <small><Badge tone="ok">Incorporada al ajuste</Badge></small>}</td>
                            {adjustmentMode && outsideCell(item)}
                            <td>
                              {when(item.detectado_en)}
                              {item.primera_observacion && <small>Ya finalizada en primera lectura</small>}
                            </td>
                            <td>
                              {item.programada_alguna_vez ? (
                                <>
                                  <Badge tone="warn">SÍ · OTRA SEMANA</Badge>
                                  <small>Primera programación: {item.primera_semana_programada || "—"}</small>
                                </>
                              ) : (
                                <Badge tone="ok">NO · SIN PROGRAMACIÓN REGISTRADA</Badge>
                              )}
                            </td>
                            <td>{item.area_codigo || "—"}</td>
                            <td>{item.activo_codigo || "—"}</td>
                            <td><span className="v2-plan">{item.plan_trabajo || "—"}</span></td>
                          </tr>
                        ))}
                        {!visibleOutsideRows.length && (
                          <tr><td colSpan={adjustmentMode ? 7 : 6} className="v2-empty">
                            {outsideRows.length ? "No hay OT que coincidan con los filtros." : "No se detectaron finalizaciones fuera de la programación de esta semana."}
                          </td></tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                  {filteredOutsideRows.length > 20 && (
                    <button type="button" onClick={() => setShowAllWeeklyOutside(!showAllWeeklyOutside)}>
                      {showAllWeeklyOutside ? "Mostrar primeras 20"
                        : `Mostrar todas las ${number(filteredOutsideRows.length)} OT filtradas`}
                    </button>
                  )}
                  {weeklyOutside.recortado && (
                    <p className="v2-warning">
                      Se muestran hasta {number(weeklyOutside.limite)} OT.
                      El total incluye todas las detectadas.
                    </p>
                  )}
                </>
              ) : (
                <p className="v2-empty">No se ha consultado el historial de cambios de la semana.</p>
              )}
            </section>
          )}


            <div className="weekly-tracking-filters">
              <label>
                <span>Área</span>
                <select value={areaFilter} onChange={(event) => setAreaFilter(event.target.value)}>
                  <option value="">Todas las áreas</option>
                  {areas.map(([code, name]) => (
                    <option key={code} value={code}>{code}{name ? ` · ${name}` : ""}</option>
                  ))}
                </select>
              </label>
              <label className="search">
                <span>Buscar</span>
                <input
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="OT, equipo o plan..."
                />
              </label>
              <div className="weekly-tracking-visible">
                <span>Visibles</span>
                <b>{visibleRows.length} / {tableRows.length}</b>
              </div>
            </div>

            <div className="v2-table-wrap weekly-tracking-board-table">
              <table>
                <thead>
                  <tr>
                    <th>Estado</th>
                    <th>OT</th>
                    <th>Área</th>
                    <th>Equipo</th>
                    <th>Plan de trabajo</th>
                    <th>Condición</th>
                    <th>Origen</th>
                    <th>H-H</th>
                    <th>Estado calendario</th>
                    <th>Actualizar</th>
                    {adjustmentMode && <th>Retirar / comentario</th>}
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((row) => {
                    const done = row.finalizado === true;
                    const pendingRow = row.finalizado === false;
                    const annulledRow = row.anulado === true;
                    return (
                      <tr
                        key={row.programacion_item_id || "inc:" + row.numero_ot}
                        className={done ? "tracking-row-finished" : pendingRow ? "tracking-row-pending" : "tracking-row-unchecked"}
                      >
                        <td>
                          {done
                            ? <Badge tone="ok">FINALIZADA ✓</Badge>
                            : pendingRow
                              ? <Badge tone="warn">PENDIENTE</Badge>
                              : <Badge>SIN VALIDAR</Badge>}
                        </td>
                        <td><b>{row.numero_ot || "SIN ASIGNAR"}</b>{row.ajuste === "INCORPORADA FUERA DE PROGRAMACIÓN" && <small><Badge tone="ok">Incorporada</Badge></small>}</td>
                        <td><Badge>{row.area_codigo || "—"}</Badge><small>{row.area_nombre || ""}</small></td>
                        <td><b>{row.activo_codigo || "—"}</b><small>{row.activo_descripcion || ""}</small></td>
                        <td><span className="v2-plan">{row.plan_trabajo || "—"}</span><small>{row.descripcion_grupo || ""}</small></td>
                        <td>{row.programacion_item_id == null ? "—" : row.requiere_parada ? <Badge tone="stop">Equipo detenido</Badge> : <Badge tone="ok">Equipo operando</Badge>}</td>
                        <td>{row.programacion_item_id == null ? <Badge>FUERA DE PROGRAMACIÓN</Badge> : row.origen === "BACKLOG" || row.origen_backlog ? <Badge tone="backlog">BACKLOG</Badge> : <Badge>PMP DEL MES</Badge>}</td>
                        <td><b>{row.hh_programadas == null ? "Sin dato" : fmt(row.hh_programadas)}</b></td>
                        <td>
                          <span>{row.estado_calendario || (latest ? "Sin coincidencia" : "Aún sin carga")}</span>
                          {row.coincidencia === "GOOGLE_SHEETS_HISTORICO" && (
                            <small>Validada en BASE DE DATOS de un mes anterior; sin modificar cierres históricos</small>
                          )}
                          {row.discrepancia_manual_excel && <small className="tracking-discrepancy">Difiere del estado manual</small>}
                        </td>
                        <td>
                          {!closed && row.programacion_item_id != null && !adjustmentMode && !viewingAdjusted && <select value={row.estado_manual || ""} disabled={savingManual === row.programacion_item_id} onChange={(event) => event.target.value && saveManualStatus(row, event.target.value)}>
                            <option value="">Automático</option><option value="FINALIZADA">Finalizada</option><option value="PENDIENTE">Pendiente</option><option value="ANULADA">Anulada</option>
                          </select>}
                          {row.origen_estado === "MANUAL" && <small>Manual</small>}
                        </td>
                        {adjustmentMode && <td className="tf-reprogram-cell">{row.programacion_item_id != null && eligibleOut.has(Number(row.programacion_item_id)) ? <>
                          <label className={"tf-reprogram-pick remove"+(withdraw.includes(Number(row.programacion_item_id))?" selected":"")}><input type="checkbox" checked={withdraw.includes(Number(row.programacion_item_id))} disabled={reprogrammingBusy} onChange={()=>toggleWithdrawal(row)}/> Quitar</label>
                          {withdraw.includes(Number(row.programacion_item_id)) && <textarea className="tf-reprogram-row-note" aria-label={"Comentario retiro " + row.numero_ot} rows={2} maxLength={300} placeholder="Comentario opcional por OT" value={outComments[row.programacion_item_id] || ""} onChange={e=>setOutComments(prev=>({...prev,[row.programacion_item_id]:e.target.value}))}/>}
                        </> : "—"}</td>}
                      </tr>
                    );
                  })}
                  {!visibleRows.length && (
                    <tr><td colSpan={adjustmentMode ? 11 : 10} className="v2-empty">{viewingAdjusted && !adjustment ? (reprogrammingError ? "No se pudo consultar la programación ajustada." : "Consultando programación ajustada…") : "No hay actividades con estos filtros."}</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            {(showUnplanned || adjustmentMode) && !useAuditedOutside && (
              <div className="weekly-tracking-unplanned weekly-tracking-unplanned-inline">
            <div className="v2-section-head">
              <div>
                <span className="v2-kicker">EJECUCIÓN NO PROGRAMADA</span>
                <h3>OT finalizadas fuera de la programación semanal</h3>
                <p>
                  Se muestran únicamente OT finalizadas cuya FechaFinOrden cae dentro del corte
                  {week ? ` ${week.from} al ${week.to}` : ""}. Estas OT se controlan aparte y
                  no alteran el cumplimiento de la programación original.
                </p>
              </div>
              <Badge tone={number(unplannedSummary.nuevas_ultima_carga) ? "warn" : undefined}>
                {number(unplannedSummary.total)} OT acumuladas
              </Badge>
            </div>

            <div className="weekly-tracking-unplanned-kpis">
              <article>
                <span>No programadas semana</span>
                <b>{number(unplannedSummary.total)}</b>
                <small>ejecución adicional acumulada</small>
              </article>
              <article className={number(unplannedSummary.nuevas_ultima_carga) ? "new" : ""}>
                <span>Nuevas última carga</span>
                <b>{number(unplannedSummary.nuevas_ultima_carga)}</b>
                <small>detectadas por primera vez en esta carga</small>
              </article>
              <article>
                <span>H-H estimadas</span>
                <b>{fmt(unplannedSummary.hh_estimada)}</b>
                <small>cuando el PMP permite calcularlas</small>
              </article>
              <article>
                <span>% ejecución no programada</span>
                <b>{fmt(unplannedSummary.participacion_pct)}%</b>
                <small>sobre OT finalizadas detectadas</small>
              </article>
            </div>

            {outsideFilters}
            <div className="v2-table-wrap weekly-tracking-unplanned-table">
              <table>
                <thead>
                  <tr>
                    <th>Fecha fin</th>
                    <th>OT</th>
                    {adjustmentMode && <th>Incorporar / comentario</th>}
                    <th>Área</th>
                    <th>Equipo</th>
                    <th>Plan de trabajo</th>
                    <th>Origen</th>
                    <th>H-H</th>
                    <th>Primera detección</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleOutsideRows.map((row) => (
                    <tr key={row.id} className={row.nueva_ultima_carga ? "unplanned-new" : ""}>
                      <td><b>{when(row.fecha_fin_orden)}</b></td>
                      <td>
                        <b>{row.numero_ot || "—"}</b>
                        {row.nueva_ultima_carga && <small><Badge tone="warn">NUEVA</Badge></small>}
                        {viewingAdjusted && !adjustmentMode && appliedIn.has(keyOT(row.numero_ot)) && <small><Badge tone="ok">Incorporada al ajuste</Badge></small>}
                      </td>
                      {adjustmentMode && outsideCell(row)}
                      <td><Badge>{row.area_codigo || "—"}</Badge><small>{row.area_nombre || ""}</small></td>
                      <td><b>{row.activo_codigo || "—"}</b><small>{row.activo_descripcion || ""}</small></td>
                      <td><span className="v2-plan">{row.plan_trabajo || "—"}</span></td>
                      <td>
                        <Badge tone={unplannedOriginTone(row.origen)}>
                          {UNPLANNED_ORIGIN_LABELS[row.origen] || row.origen || "SIN CLASIFICAR"}
                        </Badge>
                        <small>{row.detalle_origen || ""}</small>
                      </td>
                      <td><b>{fmt(row.hh_estimada)}</b></td>
                      <td><span>{when(row.primera_deteccion_en)}</span></td>
                    </tr>
                  ))}
                  {!visibleOutsideRows.length && (
                    <tr>
                      <td colSpan={adjustmentMode ? 9 : 8} className="v2-empty">
                        {outsideRows.length ? "No hay OT que coincidan con los filtros." : "No se han detectado OT finalizadas fuera de la programación para esta semana."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
              </div>
            )}
          </section>

          {canViewAdjustment && (
            <section className="v2-panel tf-withdrawal-history" aria-label="Órdenes retiradas y comentarios">
              <div className="v2-section-head">
                <div><span className="v2-kicker">TRAZABILIDAD DE LA REPROGRAMACIÓN</span>
                  <h3>Órdenes retiradas de la programación</h3>
                  <p>Consulta los cambios guardados de esta semana y especialidad, en cualquiera de las dos versiones.</p>
                </div>
                {adjustment && <Badge tone="warn">{withdrawals.filter(c=>c.estado==="Retirada").length} retiradas · {withdrawals.length} registros</Badge>}
              </div>
              {!adjustment ? <p className={reprogrammingError?"tf-reprogram-alert":"tf-reprogram-hint"}>{reprogrammingError || "Consultando historial de retiros…"}{reprogrammingError && <button type="button" className="tf-plan-retry" onClick={()=>setReprogrammingRevision(v=>v+1)}>Reintentar</button>}</p> :
                <div className="v2-table-wrap tf-withdrawal-table"><table>
                  <thead><tr><th>OT retirada</th><th>Área / equipo</th><th>Cuadro de origen</th><th>OT incorporada</th><th>Comentario registrado</th><th>Fecha</th><th>Estado</th></tr></thead>
                  <tbody>{withdrawals.map(c=><tr key={c.id}>
                    <td><b>{c.ot_retirada}</b><small>{c.retirada?.plan_trabajo || ""}</small></td>
                    <td>{c.retirada?.area_codigo || "—"}<small>{c.retirada?.activo_codigo || "—"}</small></td>
                    <td>{c.destino}</td>
                    <td><b>{c.ot_incorporada}</b><small>{c.incorporada?.plan_trabajo || ""}</small></td>
                    <td className="tf-withdrawal-comment">{c.motivo || "—"}{c.comentario_reincorporacion && <small>Reincorporación: {c.comentario_reincorporacion}</small>}</td>
                    <td>{when(c.registrado_en)}</td>
                    <td><Badge tone={c.estado==="Retirada"?"warn":c.estado==="Reincorporada"?"ok":c.estado==="Revisar conflicto"?"stop":undefined}>{c.estado}</Badge></td>
                  </tr>)}
                  {!withdrawals.length && <tr><td colSpan={7} className="v2-empty">No hay retiros registrados para esta semana y especialidad.</td></tr>}</tbody>
                </table></div>}
            </section>
          )}

          <section className="v2-panel weekly-tracking-area-progress">
            <div className="v2-section-head">
              <div>
                <span className="v2-kicker">AVANCE POR ÁREA</span>
                <h3>Estado de la programación {viewingAdjusted ? "ajustada" : "original"} por área</h3>
                <p>Selecciona un área para consultar únicamente sus indicadores de programación.</p>
              </div>
              <label className="weekly-tracking-area-filter">
                <span>Área</span>
                <select
                  value={selectedAreaProgress ? String(selectedAreaProgress.area_codigo || "") : ""}
                  onChange={(event) => setAreaProgressFilter(event.target.value)}
                  disabled={!areaProgressRows.length}
                >
                  {!areaProgressRows.length && <option value="">Sin áreas disponibles</option>}
                  {areaProgressRows.map((row) => (
                    <option key={row.area_codigo} value={row.area_codigo}>
                      {row.area_codigo}{row.area_nombre ? ` · ${row.area_nombre}` : ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {selectedAreaProgress ? (
              <>
                <div className="weekly-tracking-area-title">
                  <Badge>{selectedAreaProgress.area_codigo}</Badge>
                  <span>{selectedAreaProgress.area_nombre || "Área seleccionada"}</span>
                </div>
                <div className="weekly-tracking-kpis weekly-tracking-area-kpis">
                  <article>
                    <span>Programadas</span>
                    <b>{number(selectedAreaProgress.programadas)}</b>
                    <small>{displayHH(selectedAreaProgress.hh_programadas,selectedAreaProgress.hh_sin_dato)} H-H programadas</small>
                  </article>
                  <article className="ok">
                    <span>Finalizadas</span>
                    <b>{number(selectedAreaProgress.finalizadas)}</b>
                    <small>{displayHH(selectedAreaProgress.hh_finalizadas,selectedAreaProgress.hh_finalizadas_sin_dato)} H-H finalizadas</small>
                  </article>
                  <article className="pending">
                    <span>Pendientes</span>
                    <b>{number(selectedAreaProgress.pendientes)}</b>
                    <small>{displayHH(selectedAreaProgress.hh_pendientes,selectedAreaProgress.hh_pendientes_sin_dato)} H-H pendientes</small>
                  </article>
                  <article className={number(selectedAreaProgress.sin_coincidencia) ? "warn" : ""}>
                    <span>Sin coincidencia</span>
                    <b>{number(selectedAreaProgress.sin_coincidencia)}</b>
                    <small>OT sin validación automática</small>
                  </article>
                  <article className="ok">
                    <span>Avance OT</span>
                    <b>{fmt(selectedAreaProgress.avance_ot_pct)}%</b>
                    <small>Sobre OT programadas del área</small>
                  </article>
                  <article className="ok">
                    <span>Avance H-H</span>
                    <b>{displayPct(selectedAreaProgress.avance_hh_pct)}</b>
                    <small>{displayHH(selectedAreaProgress.hh_finalizadas,selectedAreaProgress.hh_finalizadas_sin_dato)} / {displayHH(selectedAreaProgress.hh_programadas,selectedAreaProgress.hh_sin_dato)} H-H</small>
                  </article>
                </div>
              </>
            ) : (
              <div className="v2-empty">No hay actividades disponibles para esta programación.</div>
            )}
          </section>

          <section className="v2-panel">
            <div className="v2-section-head">
              <div>
                <span className="v2-kicker">HISTORIAL DE CARGAS</span>
                <h3>Evolución de la semana</h3>
                <p>
                  Cada fila representa una fotografía del avance de esta especialidad.
                  Las sincronizaciones sin cambios no crean fotografías duplicadas.
                  La bitácora inferior registra todas las sincronizaciones del mes.
                </p>
                {latest && (
                  <p>
                    <strong>Estado original registrado: {originalFinalized} de {originalProgrammed} OT finalizadas
                    {" · "}{fmt(originalOtPct)}% de cumplimiento.</strong>
                    {" "}Último cambio de avance: {when(snapshotAt)}.
                    {closed ? (
                      <> Semana cerrada: se conserva la información aprobada.</>
                    ) : lastSourceCheckAt ? (
                      <>
                        {" "}Última comprobación de BASE DE DATOS: {when(lastSourceCheckAt)}.
                        {checkedSinceLastChange && (
                          <> Desde el último cambio del seguimiento no se registraron nuevas variaciones
                          en las OT programadas de esta especialidad.</>
                        )}
                      </>
                    ) : (
                      <> Sin comprobación reciente de Google Sheets disponible.</>
                    )}
                  </p>
                )}
              </div>
              <button type="button" className="weekly-tracking-close-link" onClick={onOpenClosure}>
                Ir a Cierre semanal →
              </button>
            </div>
            <div className="v2-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Fecha de carga</th>
                    <th>Archivo cargado</th>
                    <th>Programadas finalizadas</th>
                    <th>No programadas nuevas</th>
                    <th>Programadas pendientes</th>
                    <th>Sin coincidencia</th>
                    <th>Avance OT programadas</th>
                    <th>Avance H-H programadas</th>
                  </tr>
                </thead>
                <tbody>
                  {(tracking?.history || []).map((row) => (
                    <tr key={row.id}>
                      <td>
                        <b>{when(row.registrado_en)}</b>
                      </td>
                      <td>
                        <span className="v2-plan">{row.archivo_nombre}</span>
                      </td>
                      <td>
                        <b>{number(row.finalizados)} OT</b>
                        <small>{fmt(row.hh_finalizadas)} H-H finalizadas</small>
                      </td>
                      <td>
                        <b>{number(row.no_programadas_nuevas)} OT</b>
                        <small>{fmt(row.hh_no_programadas_nuevas)} H-H adicionales</small>
                      </td>
                      <td>
                        <b>{number(row.pendientes)} OT</b>
                        <small>{fmt(row.hh_pendientes)} H-H pendientes</small>
                      </td>
                      <td>
                        <b>{number(row.sin_coincidencia)} OT</b>
                        <small>Sin validación automática</small>
                      </td>
                      <td>
                        <b>{fmt(row.avance_ot_pct)}%</b>
                        <small>Solo programación semanal</small>
                      </td>
                      <td>
                        <b>{fmt(row.avance_hh_pct)}%</b>
                        <small>{fmt(row.hh_finalizadas)} / {fmt(row.hh_programadas)} H-H</small>
                      </td>
                    </tr>
                  ))}
                  {!tracking?.history?.length && (
                    <tr><td colSpan="8" className="v2-empty">Todavía no hay fotografías de avance guardadas.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {accessRole === "admin" && (
            <section className="v2-panel" aria-label="Historial de sincronizaciones de Google Sheets">
              <div className="v2-section-head">
                <div>
                  <span className="v2-kicker">BITÁCORA DE SINCRONIZACIÓN · MES</span>
                  <h3>Actualizaciones de Google Sheets</h3>
                  <p>
                    Se muestran las últimas sincronizaciones del mes seleccionado, incluidas las que
                    encontraron 0 cambios. Los conteos son del mes completo y no representan
                    avances adicionales de esta semana.
                  </p>
                </div>
              </div>
              <div className="v2-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Fecha de actualización</th>
                      <th>Origen</th>
                      <th>Resultado</th>
                      <th>OT únicas revisadas</th>
                      <th>Estados modificados</th>
                      <th>Movimientos backlog</th>
                      <th>Fotografías semanales</th>
                      <th>Observación</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(sheetSync?.historial || []).map((run) => {
                      const completed = run.estado === "COMPLETADA";
                      const changed = number(run.estados_cambiados);
                      const backlog = number(run.backlog_conciliado);
                      const newOrders = number(run.ots_nuevas);
                      const weekly = number(run.seguimientos_actualizados);
                      const noChanges = completed && changed === 0 && backlog === 0 && newOrders === 0 && weekly === 0;
                      return (
                        <tr key={run.id}>
                          <td><b>{when(run.terminado_en || run.iniciado_en)}</b></td>
                          <td><b>{run.origen === "CRON" ? "Automática" : "Manual"}</b></td>
                          <td>
                            <Badge tone={completed ? "ok" : run.estado === "ERROR" ? "stop" : "warn"}>
                              {completed ? "Completada" : run.estado === "ERROR" ? "Error" : "Omitida"}
                            </Badge>
                          </td>
                          <td><b>{completed ? number(run.ots_validas) + " OT" : "—"}</b></td>
                          <td><b>{completed ? changed + " OT" : "—"}</b></td>
                          <td><b>{completed ? backlog : "—"}</b></td>
                          <td><b>{completed ? weekly : "—"}</b></td>
                          <td>
                            {noChanges ? (
                              <span>Sin novedades: la fuente se revisó correctamente.</span>
                            ) : completed ? (
                              <span>
                                Datos conciliados con BASE DE DATOS.
                                {number(run.resumen?.historicos_verificados) > 0 &&
                                  ` ${number(run.resumen?.historicos_verificados)} finalizaciones históricas verificadas para programación abierta.`}
                              </span>
                            ) : (
                              <span>{run.error_resumido || "No se aplicaron cambios."}</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                    {!sheetSync?.historial?.length && (
                      <tr>
                        <td colSpan="8" className="v2-empty">
                          Aún no hay sincronizaciones registradas para este mes.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}




