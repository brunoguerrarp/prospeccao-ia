-- Dados do cadastro guardados para a etapa de pesquisa. Seguro para rodar mais de uma vez.
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS email_receita TEXT,
    ADD COLUMN IF NOT EXISTS situacao      TEXT,
    ADD COLUMN IF NOT EXISTS uf            TEXT;

CREATE INDEX IF NOT EXISTS empresas_capital_idx ON empresas (capital_social DESC NULLS LAST);
