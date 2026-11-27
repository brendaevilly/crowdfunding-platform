-- Baseline PostgreSQL do serviço aportes (equivale às migrations SQLite 001-006).
-- Valores monetários em centavos usam BIGINT (INTEGER do PostgreSQL tem 32 bits).

CREATE TABLE IF NOT EXISTS aporte (
    id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    valor BIGINT NOT NULL CHECK (valor > 0),
    status TEXT NOT NULL DEFAULT 'PENDENTE'
        CHECK (status IN ('PENDENTE', 'CONFIRMADO', 'REJEITADO')),
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);

CREATE INDEX IF NOT EXISTS idx_aporte_campanha ON aporte (campanha_id);
CREATE INDEX IF NOT EXISTS idx_aporte_investidor ON aporte (investidor_id);

CREATE TABLE IF NOT EXISTS investidor_verificado (
    investidor_id TEXT PRIMARY KEY,
    verificado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);

-- Resultado de cada POST /aportes; a chave única impede processamento duplicado.
CREATE TABLE IF NOT EXISTS aporte_requisicao (
    idempotency_key TEXT PRIMARY KEY,
    aporte_id TEXT,
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    valor BIGINT NOT NULL CHECK (valor > 0),
    status_http INTEGER NOT NULL,
    resposta_json TEXT NOT NULL,
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    FOREIGN KEY (aporte_id) REFERENCES aporte(id)
);

CREATE INDEX IF NOT EXISTS idx_aporte_requisicao_aporte ON aporte_requisicao (aporte_id);

CREATE TABLE IF NOT EXISTS investidor_status (
    investidor_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('ATIVO', 'BLOQUEADO')),
    alterado_em TEXT NOT NULL
);

-- Reconciliação de aportes confirmados com a Custódia.
CREATE TABLE IF NOT EXISTS aporte_custodia (
    aporte_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'PENDENTE'
        CHECK (status IN ('PENDENTE', 'CONCILIADO')),
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    conciliado_em TEXT,
    sinalizado_em TEXT,
    FOREIGN KEY (aporte_id) REFERENCES aporte(id)
);

CREATE INDEX IF NOT EXISTS idx_aporte_custodia_status ON aporte_custodia (status);
CREATE INDEX IF NOT EXISTS idx_aporte_custodia_pendentes ON aporte_custodia (status, criado_em);
