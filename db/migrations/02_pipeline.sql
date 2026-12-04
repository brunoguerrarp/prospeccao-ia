-- Fluxo automático de prospecção. Seguro para rodar mais de uma vez.
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS razao_social    TEXT,
    ADD COLUMN IF NOT EXISTS cnae            TEXT,
    ADD COLUMN IF NOT EXISTS porte           TEXT,
    ADD COLUMN IF NOT EXISTS capital_social  NUMERIC,
    ADD COLUMN IF NOT EXISTS email_inst      TEXT,
    ADD COLUMN IF NOT EXISTS email_origem    TEXT,
    ADD COLUMN IF NOT EXISTS telefone        TEXT,
    ADD COLUMN IF NOT EXISTS fonte           TEXT,
    ADD COLUMN IF NOT EXISTS site_confirmado BOOLEAN NOT NULL DEFAULT false,
    -- descoberta -> enriquecida -> pesquisada | descartada
    ADD COLUMN IF NOT EXISTS etapa           TEXT NOT NULL DEFAULT 'manual',
    ADD COLUMN IF NOT EXISTS decisao         TEXT,      -- prospectar | revisar | descartar
    ADD COLUMN IF NOT EXISTS motivo          TEXT,
    ADD COLUMN IF NOT EXISTS prioridade      TEXT,      -- A | B
    ADD COLUMN IF NOT EXISTS aderencia       INT;

CREATE INDEX IF NOT EXISTS empresas_etapa_idx ON empresas (etapa);
CREATE INDEX IF NOT EXISTS mensagens_status_idx ON mensagens (status);
