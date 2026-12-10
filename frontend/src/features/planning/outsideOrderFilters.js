const normalize = value => String(value ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g,"").trim().toLowerCase();
const area = row => String(row.area_codigo || "SIN ÁREA");
export function outsideAreas(rows) {
  const unique = new Map();
  for (const row of rows) {
    const code = area(row);
    if (!unique.has(code) || !unique.get(code)) unique.set(code,row.area_nombre || "");
  }
  return [...unique.entries()].sort((a,b)=>a[0].localeCompare(b[0],"es"));
}
export function filterOutsideOrders(rows,areaFilter,search) {
  const term=normalize(search);
  return rows.filter(row=>(!areaFilter || area(row)===areaFilter) &&
    (!term || [row.numero_ot,row.area_codigo,row.area_nombre,row.activo_codigo,row.activo_descripcion,row.plan_trabajo,row.descripcion_grupo,row.origen,row.detalle_origen].some(v=>normalize(v).includes(term))));
}
