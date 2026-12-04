-- Allow an explicitly source-confirmed OPERACIÓN reclassification to be
-- excluded from future maintenance backlog without calling it ANULADA.
-- No work-order, calendar or weekly programming row is deleted or rewritten.
ALTER TABLE programacion.backlog_v2
    DROP CONSTRAINT backlog_v2_estado_seguimiento_check;

ALTER TABLE programacion.backlog_v2
    ADD CONSTRAINT backlog_v2_estado_seguimiento_check
    CHECK (estado_seguimiento::text = ANY (ARRAY[
        'PENDIENTE_DISPONIBLE',
        'PENDIENTE_PROGRAMADA',
        'FINALIZADA',
        'ANULADA',
        'EXCLUIDA_OPERACION'
    ]::text[]));
