-- Complemento de seguimiento, no reescribe programación ni cierres.
CREATE TABLE IF NOT EXISTS programacion.reprogramacion_semanal_auditoria_v2 (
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
  UNIQUE(programacion_id, item_retirado_id),
  UNIQUE(programacion_id, ot_retirada),
  UNIQUE(programacion_id, ot_incorporada),
  CHECK (ot_retirada <> ot_incorporada)
);
ALTER TABLE programacion.reprogramacion_semanal_auditoria_v2 ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON programacion.reprogramacion_semanal_auditoria_v2 FROM anon, authenticated;
COMMENT ON TABLE programacion.reprogramacion_semanal_auditoria_v2 IS 'Sustituciones auditadas de seguimiento; no modifican el plan original.';
