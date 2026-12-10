import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
const source = readFileSync(new URL("../src/components/WeeklyTracking.jsx",import.meta.url),"utf8");
test("viewing an adjusted program is separate from editing",()=>{
  assert.ok(source.includes('const needsAdjustment = canViewAdjustment && (viewingAdjusted || reprogrammingOpenId === id)'));
  assert.ok(source.includes('const tableRows = viewingAdjusted'));
  assert.ok(source.includes('aria-label="Consultar versión de programación"'));
  assert.ok(source.indexOf('aria-label="Consultar versión de programación"') < source.indexOf('aria-label="Reprogramación semanal"'));
  assert.ok(source.includes('!adjustmentMode && !viewingAdjusted && <select'));
  assert.ok(source.includes('planView.id !== id || planView.original'));
});
test("closing the editor does not reset the viewed version",()=>{
  const reset = source.slice(source.indexOf('setWithdraw([]); setInclude([]); setOutComments({}); setInComments({});'), source.indexOf('function toggleWithdrawal'));
  assert.ok(!reset.includes('setShowOriginalPlan('));
  assert.ok(source.includes('setConfirmedAdjustment(false); setShowOriginalPlan(false);'));
});
