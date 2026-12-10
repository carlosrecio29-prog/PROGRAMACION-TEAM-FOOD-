-- Append-only ledger; existing schedules, closures, and audit rows are untouched.
CREATE TABLE IF NOT EXISTS programacion.reprogramacion_semanal_evento_v2 (
 id bigserial PRIMARY KEY,
 programacion_id bigint NOT NULL REFERENCES programacion.programacion_semanal_v2(id) ON DELETE RESTRICT,
 item_retirado_id bigint NOT NULL,
 ot_retirada text NOT NULL,
 ot_incorporada text NOT NULL,
 retirada jsonb NOT NULL,
 incorporada jsonb NOT NULL,
 motivo text NOT NULL CHECK (length(btrim(motivo)) BETWEEN 1 AND 1000),
 actor text NOT NULL,
 registrado_en timestamptz NOT NULL DEFAULT now(),
 reversion_de bigint,
 UNIQUE (programacion_id,reversion_de),
 CHECK (ot_retirada <> ot_incorporada)
);
CREATE INDEX IF NOT EXISTS idx_reprogramacion_evento_semana ON programacion.reprogramacion_semanal_evento_v2(programacion_id,id);
ALTER TABLE programacion.reprogramacion_semanal_evento_v2 ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON programacion.reprogramacion_semanal_evento_v2 FROM anon, authenticated;
COMMENT ON TABLE programacion.reprogramacion_semanal_evento_v2 IS 'Sustituciones y reincorporaciones auditadas; reversion_de apunta al evento original (negativo si pertenece al historial anterior).';
