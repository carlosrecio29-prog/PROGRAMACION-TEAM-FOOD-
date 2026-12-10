// UI preference only: never persisted to the maintenance database.
export const MONTH_STORAGE_KEY = "cek-global.mtto.selected-month.v1";
export function validMonth(value) {
  if (typeof value !== "number" && typeof value !== "string") return null;
  if (typeof value === "string" && !/^\d{1,2}$/.test(value)) return null;
  const n=Number(value);
  return Number.isInteger(n) && n>=1 && n<=12 ? n : null;
}
export function defaultMonth(year, now=new Date()) {
  const parts=new Intl.DateTimeFormat("en-US",{timeZone:"America/Bogota",year:"numeric",month:"numeric"}).formatToParts(now);
  const currentYear=Number(parts.find(p=>p.type==="year").value);
  const currentMonth=Number(parts.find(p=>p.type==="month").value);
  return currentYear>year ? 12 : currentYear<year ? 1 : currentMonth;
}
export function loadSelectedMonth(year, storage, now=new Date()) {
  try {
    const saved=JSON.parse(storage?.getItem(MONTH_STORAGE_KEY) || "null");
    if (saved?.year===year && validMonth(saved.month)!==null) return validMonth(saved.month);
  } catch {}
  return defaultMonth(year,now);
}
export function saveSelectedMonth(year,month,storage) {
  const n=validMonth(month);
  if(n===null)return false;
  try {
    if(!storage)return false;
    storage.setItem(MONTH_STORAGE_KEY,JSON.stringify({year,month:n}));
    return true;
  } catch {return false;}
}
export function browserMonthStorage(){
  try{return window.localStorage;}catch{return null;}
}
