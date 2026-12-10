const round = n => Math.round((n + Number.EPSILON) * 100) / 100;
const pct = (a,b) => b > 0 ? round(100*a/b) : 0;
export function summarizeWeeklyVersion(rows) {
  let finalized=0,pending=0,annulled=0,unknown=0,hh=0,doneHH=0,pendingHH=0,missingHH=0,missingDoneHH=0,missingPendingHH=0;
  for (const row of rows) {
    const isAnnulled = row.anulado === true;
    const isDone = !isAnnulled && row.finalizado === true;
    const isPending = !isAnnulled && row.finalizado === false;
    if (isAnnulled) {annulled++;continue;}
    if (isDone) finalized++; else if (isPending) pending++; else unknown++;
    const value = row.hh_programadas;
    if (value == null || value === "" || !Number.isFinite(Number(value)) || Number(value)<0) {
      missingHH++; if(isDone) missingDoneHH++; if(isPending) missingPendingHH++; continue;
    }
    const h=Number(value);hh+=h;if(isDone) doneHH+=h;if(isPending)pendingHH+=h;
  }
  return {programadas:rows.length,finalizadas:finalized,pendientes:pending,anuladas:annulled,
    sin_coincidencia:unknown,hh_programadas:round(hh),hh_finalizadas:round(doneHH),hh_pendientes:round(pendingHH),
    hh_sin_dato:missingHH,hh_finalizadas_sin_dato:missingDoneHH,hh_pendientes_sin_dato:missingPendingHH,
    avance_ot_pct:pct(finalized,rows.length-annulled),avance_hh_pct:missingHH ? null : pct(doneHH,hh)};
}
export function summarizeWeeklyVersionByArea(rows) {
  const groups=new Map();
  for(const row of rows) {
    const key=String(row.area_codigo || "SIN ÁREA");
    if(!groups.has(key))groups.set(key,{area_codigo:key,area_nombre:row.area_nombre || "",rows:[]});
    const group=groups.get(key);group.rows.push(row);if(!group.area_nombre && row.area_nombre)group.area_nombre=row.area_nombre;
  }
  return [...groups.values()].map(({rows,...group})=>({...group,...summarizeWeeklyVersion(rows)})).sort((a,b)=>a.area_codigo.localeCompare(b.area_codigo));
}
export function withdrawalHistory(adjustment) {
  const reversed=new Set(adjustment?.revertidos || []);
  const conflicts=new Set(adjustment?.conflictos || []);
  const active=new Set(adjustment?.activos || []);
  return (adjustment?.cambios || []).filter(c=>c.reversion_de == null).map(c=>{
    const reverse=(adjustment.cambios || []).find(e=>e.reversion_de===c.id);
    const row=c.retirada || {};
    return {...c,estado:reversed.has(c.id)?"Reincorporada":conflicts.has(c.id)?"Revisar conflicto":active.has(c.id)?"Retirada":"Histórica",
      destino:row.origen==="BACKLOG" || row.origen_backlog ? "Backlog" : row.requiere_parada===true ? "Equipo detenido" : row.requiere_parada===false ? "Equipo operando" : "Sin dato",
      comentario_reincorporacion:reverse?.motivo || ""};
  });
}
