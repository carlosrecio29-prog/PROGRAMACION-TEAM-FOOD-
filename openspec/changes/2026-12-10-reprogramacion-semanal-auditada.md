# Reprogramación semanal auditada

- Nueva vista en Seguimiento de programación: original versus ajustada, por semana y especialidad.
- Cada sustitución individual retira una OT explícitamente pendiente y agrega una OT finalizada fuera del corte, validada contra la fuente del indicador existente (historial Sheets desde noviembre 2026, seguimiento anterior para períodos previos).
- Motivo obligatorio, instante del servidor, identificador de sesión administrativa, snapshots de ambas OT. No se altera la fuente, programación original, backlog, cierres ni KPI oficiales. No se cambia el estado de la OT retirada.
- Solo administrador y semana abierta para guardar. La vista conserva las sustituciones al actualizar. No se permiten duplicados de OT ni sustituciones de OT finalizadas/anuladas/sin validar. Si el original cambió posteriormente, se señala conflicto y no se oculta una OT posteriormente finalizada.
- GET/POST /api/v2/programming/{id}/reprogramming: GET devuelve original, candidatos, cambios y vista ajustada; POST recibe item_id, numero_ot, motivo. Validación en servidor. La detección no equivale a fecha física; el operador confirma que corresponde al corte.
- Decisiones de esta primera versión: intercambio 1 a 1, sin modificación de reportes/cierres ni reversión automática. H-H incorporadas solo cuando se conoce el valor del seguimiento; no imputar cero a valores desconocidos. No se desplegará sin pruebas y migración.
