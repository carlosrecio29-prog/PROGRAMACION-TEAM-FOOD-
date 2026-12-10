import assert from "node:assert/strict";import test from "node:test";
import {summarizeWeeklyVersion,summarizeWeeklyVersionByArea,withdrawalHistory} from "../src/features/planning/weeklyVersionMetrics.js";
test("adjusted indicators match selected rows and area",()=>{
 const original=[{numero_ot:"A",area_codigo:"ENV",finalizado:false,hh_programadas:4},{numero_ot:"B",area_codigo:"ENV",finalizado:true,hh_programadas:6}];
 const adjusted=[{numero_ot:"C",area_codigo:"SOP",finalizado:true,hh_programadas:2},original[1]];
 assert.equal(summarizeWeeklyVersion(original).avance_ot_pct,50);
 const m=summarizeWeeklyVersion(adjusted);assert.equal(m.avance_ot_pct,100);assert.equal(m.hh_programadas,8);assert.equal(m.avance_hh_pct,100);
 assert.equal(summarizeWeeklyVersionByArea(adjusted).find(r=>r.area_codigo==="SOP").finalizadas,1);
});
test("unknown hours do not make a false percentage; annulled rows excluded",()=>{
 const m=summarizeWeeklyVersion([{finalizado:true,hh_programadas:null},{finalizado:false,hh_programadas:4},{anulado:true,hh_programadas:10}]);
 assert.equal(m.avance_ot_pct,50);assert.equal(m.avance_hh_pct,null);assert.equal(m.hh_programadas,4);assert.equal(m.hh_sin_dato,1);assert.equal(m.anuladas,1);
});
test("saved comments and reversals are retained",()=>{
 const a={activos:[2],revertidos:[1],conflictos:[],cambios:[{id:1,motivo:"Falta de repuesto",retirada:{requiere_parada:true}},{id:2,motivo:"Prioridad",retirada:{origen_backlog:true}},{id:3,reversion_de:1,motivo:"Disponible"}]};
 const h=withdrawalHistory(a);assert.equal(h.length,2);assert.equal(h[0].estado,"Reincorporada");assert.equal(h[0].comentario_reincorporacion,"Disponible");assert.equal(h[1].destino,"Backlog");assert.equal(h[1].motivo,"Prioridad");
});
