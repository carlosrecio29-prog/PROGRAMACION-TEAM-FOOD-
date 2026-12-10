import { useEffect, useState } from "react";

export async function request(id, payload, restore = false) {
  const response = await fetch("/api/v2/programming/" + id + "/reprogramming" + (restore === "batch" ? "/batch" : restore ? "/restore" : ""), {
    cache: "no-store", credentials: "same-origin",
    ...(payload ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {})
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "No fue posible consultar o guardar el ajuste.");
  return result;
}

const name = r => [r.numero_ot, r.area_codigo, r.activo_codigo, r.plan_trabajo].filter(Boolean).join(" · ");
const hh = value => value == null ? "Sin dato" : Number(value).toLocaleString("es-CO", {maximumFractionDigits:2});

export default function WeeklyReprogramming({ programmingId, closed, refreshKey, onChanged, historyOnly = false }) {
  const [data, setData] = useState(null);
  const [outgoing, setOutgoing] = useState("");
  const [incoming, setIncoming] = useState("");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [filter, setFilter] = useState("");
  const [original, setOriginal] = useState(false);
  useEffect(() => {
    let active = true;
    setData(null); setError(""); setOutgoing(""); setIncoming(""); setConfirmed(false);
    request(programmingId).then(d => { if (active) setData(d); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [programmingId, refreshKey]);
  async function save(event) {
    event.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      setData(await request(programmingId, {item_id:Number(outgoing), numero_ot:incoming, motivo:reason.trim()}));
      setOutgoing(""); setIncoming(""); setReason(""); setConfirmed(false);
      setNotice("Sustitución registrada. La OT regresó a su cuadro de origen en la vista ajustada.");
      onChanged?.();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  async function restore(changeId) {
    const motivo = window.prompt("Motivo para reincorporar la OT original a la semana:");
    if (!motivo?.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      setData(await request(programmingId, {cambio_id:changeId, motivo:motivo.trim()}, true));
      setNotice("OT reincorporada. La sustituta sigue registrada como ejecutada fuera de programación.");
      onChanged?.();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  const rows = (original ? data?.original : data?.ajustada) || [];
  const visible = rows.filter(r => name(r).toLowerCase().includes(filter.toLowerCase()));
  return <section className="v2-panel weekly-tracking-unplanned tf-reprogram-history" aria-label="Reprogramación auditada">
    <h3>{historyOnly ? "Historial y reincorporación" : "Reprogramación semanal auditada"}</h3>
    <p>Retira una OT pendiente e incorpora una finalizada fuera de programación. El ajuste es una conciliación posterior: no cambia el PMP original, sus indicadores, el backlog ni el cierre oficial.</p>
    {error && <p role="alert" className="v2-warning">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!data && !error && <p>Consultando programación y ajustes…</p>}
    {data && <>
      <div className="weekly-tracking-kpis">
        <article><span>Original</span><b>{data.original_resumen.finalizadas}/{data.original_resumen.total}</b><small>{data.original_resumen.cumplimiento_ot ?? "—"}% OT</small></article>
        <article><span>Ajustada</span><b>{data.ajustada_resumen.finalizadas}/{data.ajustada_resumen.total}</b><small>{data.ajustada_resumen.cumplimiento_ot ?? "—"}% OT · conciliación</small></article>
        <article><span>Sustituciones registradas</span><b>{data.cambios.length}</b></article>
      </div>
      {data.conflictos.length > 0 && <p className="v2-warning">Hay {data.conflictos.length} cambios históricos que ya no coinciden con la programación o estado actual. No se aplican a la vista ajustada; permanecen en el historial.</p>}
      {!closed && !historyOnly && <form onSubmit={save} style={{display:"grid",gap:12}}>
        <label>OT programada pendiente que sale
          <select required value={outgoing} onChange={e => setOutgoing(e.target.value)}>
            <option value="">Seleccionar OT ({data.retiros.length})</option>
            {data.retiros.map(r => <option key={r.programacion_item_id} value={r.programacion_item_id}>{name(r)} · {hh(r.hh_programadas)} H-H</option>)}
          </select>
        </label>
        <label>OT finalizada fuera de programación que entra
          <select required value={incoming} onChange={e => {setIncoming(e.target.value);setConfirmed(false);}}>
            <option value="">Seleccionar OT ({data.incorporaciones.length})</option>
            {data.incorporaciones.map(r => <option key={r.numero_ot} value={r.numero_ot}>{name(r)}{r.primera_observacion ? " · Primera observación" : ""}</option>)}
          </select>
        </label>
        <label>Motivo del cambio
          <textarea required maxLength={1000} value={reason} onChange={e => setReason(e.target.value)} placeholder="Ej. Equipo no disponible; se atendió una necesidad operativa."/>
        </label>
        <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/> Confirmo que la OT incorporada corresponde al trabajo ejecutado de este corte. La fecha de detección no demuestra la fecha física de ejecución.</label>
        <button type="submit" disabled={busy || !outgoing || !incoming || !reason.trim() || !confirmed}>{busy ? "Guardando…" : "Guardar sustitución"}</button>
      </form>}
      {closed && <p>Semana cerrada: historial de solo lectura.</p>}
      {!closed && <section>
        <h4>OT retiradas disponibles en su cuadro de origen</h4>
        <p>Solo se incorporan al backlog oficial si permanecen pendientes al cierre. Reincorporar devuelve la OT original a la vista ajustada y conserva la ejecución externa en su indicador.</p>
        {[["operating","Equipo operando"],["stopped","Equipo detenido"],["backlog","Backlog"]].map(([group,label]) => <div key={group}>
          <h4>{label} · {data.retornadas?.[group]?.length || 0} OT</h4>
          <div className="v2-table-wrap"><table><thead><tr><th>OT / equipo / plan</th><th>H-H</th><th>Motivo</th><th>Acción</th></tr></thead>
          <tbody>{(data.retornadas?.[group] || []).map(row => <tr key={row.cambio_id}><td>{name(row)}</td><td>{hh(row.hh_programadas)}</td><td>{row.motivo_retiro}</td><td><button type="button" disabled={busy} onClick={()=>restore(row.cambio_id)}>Reincorporar OT</button></td></tr>)}
          {!data.retornadas?.[group]?.length && <tr><td colSpan={4}>Sin OT retiradas.</td></tr>}</tbody></table></div>
        </div>)}
      </section>}
      {!historyOnly && <><div className="weekly-tracking-filters">
        <button type="button" onClick={() => setOriginal(false)} disabled={!original}>Ver ajustada</button>
        <button type="button" onClick={() => setOriginal(true)} disabled={original}>Ver original</button>
        <label>Buscar OT<input value={filter} onChange={e => setFilter(e.target.value)} placeholder="OT, área, equipo o plan"/></label>
      </div>
      <div className="v2-table-wrap"><table>
        <thead><tr><th>OT</th><th>Área</th><th>Equipo</th><th>Plan</th><th>Estado</th><th>H-H</th><th>Origen</th></tr></thead>
        <tbody>{visible.map((r,i) => <tr key={r.programacion_item_id || r.numero_ot || i}>
          <td>{r.numero_ot}</td><td>{r.area_codigo || "—"}</td><td>{r.activo_codigo || "—"}</td><td>{r.plan_trabajo || "—"}</td>
          <td>{r.finalizado === true ? "FINALIZADA" : r.anulado ? "ANULADA" : r.finalizado === false ? "PENDIENTE" : "SIN VALIDAR"}</td>
          <td>{hh(r.hh_programadas)}</td><td>{r.ajuste || "ORIGINAL"}</td>
        </tr>)}</tbody>
      </table></div></>}
      <h4>Historial de sustituciones</h4>
      <div className="v2-table-wrap"><table>
        <thead><tr><th>Fecha</th><th>OT retirada</th><th>OT incorporada</th><th>Motivo</th><th>Registro</th></tr></thead>
        <tbody>{data.cambios.map(c => <tr key={c.id}><td>{new Date(c.registrado_en).toLocaleString("es-CO")}</td>
          <td>{c.ot_retirada} · {hh(c.retirada.hh_programadas)} H-H</td><td>{c.ot_incorporada} · {hh(c.incorporada.hh_estimada)} H-H</td>
          <td>{c.motivo}</td><td>{c.reversion_de != null ? "Reincorporación" : data.revertidos?.includes(c.id) ? "Revertida" : data.conflictos.includes(c.id) ? "Revisar conflicto" : "Aplicada"} · {c.actor}{!closed && data.activos?.includes(c.id) && data.conflictos.includes(c.id) && <button type="button" disabled={busy} onClick={()=>restore(c.id)}>Resolver mediante reincorporación</button>}</td></tr>)}</tbody>
      </table></div>
      {!data.cambios.length && <p>Aún no hay sustituciones registradas.</p>}
    </>}
  </section>;
}
