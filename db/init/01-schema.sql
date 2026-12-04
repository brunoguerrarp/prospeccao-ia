-- Prospecção IA — esquema inicial (roda só na primeira subida do banco)
CREATE EXTENSION IF NOT EXISTS vector;

-- Empresas-alvo (leads)
CREATE TABLE empresas (
    id            SERIAL PRIMARY KEY,
    nome          TEXT NOT NULL,
    cnpj          TEXT UNIQUE,
    site          TEXT,
    nicho         TEXT,            -- Autopeças, Agromáquinas, Frigorífico...
    cidade        TEXT,
    estagio       TEXT NOT NULL DEFAULT 'lead'
                  CHECK (estagio IN ('lead','qualificado','proposta','negociacao','fechado','perdido')),
    resumo_ia     TEXT,            -- pesquisa gerada pelo agent
    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Contatos, com registro de origem exigido pela LGPD (legítimo interesse)
CREATE TABLE contatos (
    id            SERIAL PRIMARY KEY,
    empresa_id    INT NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    nome          TEXT NOT NULL,
    cargo         TEXT,
    email         TEXT,
    origem_dado   TEXT NOT NULL,   -- de onde veio o contato (URL, indicação, evento)
    base_legal    TEXT NOT NULL DEFAULT 'legitimo_interesse',
    opt_out       BOOLEAN NOT NULL DEFAULT false,
    opt_out_em    TIMESTAMPTZ,
    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Mensagens: a IA gera rascunho, um humano aprova antes de enviar
CREATE TABLE mensagens (
    id            SERIAL PRIMARY KEY,
    contato_id    INT NOT NULL REFERENCES contatos(id) ON DELETE CASCADE,
    canal         TEXT NOT NULL DEFAULT 'email',
    assunto       TEXT,
    corpo         TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'rascunho'
                  CHECK (status IN ('rascunho','aprovado','enviado','respondido','descartado')),
    modelo_ia     TEXT,            -- qual modelo gerou (para comparar qualidade)
    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
    enviado_em    TIMESTAMPTZ
);

-- Base de conhecimento do RAG (portfólio da empresa, cases, normas)
CREATE TABLE documentos (
    id            SERIAL PRIMARY KEY,
    titulo        TEXT NOT NULL,
    fonte         TEXT,            -- caminho do arquivo ou URL
    criado_em     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 1024 dimensões = bge-m3 / Qwen3-Embedding-0.6B. Ajuste se trocar o modelo de embedding.
CREATE TABLE chunks (
    id            SERIAL PRIMARY KEY,
    documento_id  INT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    conteudo      TEXT NOT NULL,
    embedding     vector(1024)
);

CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX empresas_estagio_idx ON empresas (estagio);
