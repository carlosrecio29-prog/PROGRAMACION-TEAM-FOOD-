import assert from "node:assert/strict";
import test from "node:test";
import {MONTH_STORAGE_KEY,loadSelectedMonth,saveSelectedMonth,validMonth,defaultMonth} from "../src/features/planning/selectedMonth.js";
function memory(){const map=new Map();return {getItem:k=>map.get(k)??null,setItem:(k,v)=>map.set(k,v)};}
const now=new Date("2026-12-10T18:00:00Z");
test("month selection survives reloads and can be changed",()=>{
 const s=memory();
 assert.equal(loadSelectedMonth(2026,s,now),12);
 assert.equal(saveSelectedMonth(2026,11,s),true);
 assert.equal(loadSelectedMonth(2026,s,now),11);
 assert.equal(saveSelectedMonth(2026,"12",s),true);
 assert.equal(loadSelectedMonth(2026,s,now),12);
 assert.equal(saveSelectedMonth(2026,9,s),true);
 assert.equal(loadSelectedMonth(2026,s,now),9);
});
test("invalid or blocked storage does not prevent loading",()=>{
 const s=memory();
 s.setItem(MONTH_STORAGE_KEY,"{");
 assert.equal(loadSelectedMonth(2026,s,now),12);
 s.setItem(MONTH_STORAGE_KEY,JSON.stringify({year:2025,month:10}));
 assert.equal(loadSelectedMonth(2026,s,now),12);
 s.setItem(MONTH_STORAGE_KEY,JSON.stringify({year:2026,month:13}));
 assert.equal(loadSelectedMonth(2026,s,now),12);
 const blocked={getItem(){throw Error("blocked")},setItem(){throw Error("blocked")}};
 assert.equal(loadSelectedMonth(2026,blocked,now),12);
 assert.equal(saveSelectedMonth(2026,11,blocked),false);
 for(const x of [null,"",0,13,1.5,true,"1e1"])assert.equal(validMonth(x),null);
});
test("default respects Colombia calendar and configured year",()=>{
 assert.equal(defaultMonth(2026,new Date("2026-12-01T02:00:00Z")),11);
 assert.equal(defaultMonth(2026,new Date("2027-02-01T12:00:00Z")),12);
});
