import test from "node:test";
import assert from "node:assert/strict";
import {outsideAreas,filterOutsideOrders} from "../src/features/planning/outsideOrderFilters.js";
const rows=Array.from({length:30},(_,i)=>({numero_ot:"OT-"+i,area_codigo:i<25?"ENV":"QUI",area_nombre:i<25?"Envase":"Química",activo_codigo:"EQ-"+i,plan_trabajo:i===28?"Inspección eléctrica":"Lubricación"}));
test("filters full data before visible limit and accepts accents",()=>{
 assert.equal(filterOutsideOrders(rows,"QUI","inspeccion")[0].numero_ot,"OT-28");
 assert.equal(filterOutsideOrders(rows,"","OT-29").length,1);
 assert.equal(filterOutsideOrders(rows,"ENV","EQ-29").length,0);
 assert.equal(filterOutsideOrders(rows,"QUI","").length,5);
 assert.equal(filterOutsideOrders(rows,"","").length,30);
});
test("area options include missing area",()=>{
 assert.deepEqual(outsideAreas([...rows,{}]).map(x=>x[0]),["ENV","QUI","SIN ÁREA"]);
 assert.equal(filterOutsideOrders([{}],"SIN ÁREA","").length,1);
});
