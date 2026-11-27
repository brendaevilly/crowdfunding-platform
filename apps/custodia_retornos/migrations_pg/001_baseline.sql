-- Baseline PostgreSQL de custodia_retornos (equivale às migrations SQLite 001-007).
-- Valores monetários em centavos usam BIGINT (INTEGER do PostgreSQL tem 32 bits).
-- RAISE(ABORT) do SQLite vira RAISE EXCEPTION com SQLSTATE de violação de integridade,
-- que o psycopg entrega como IntegrityError (como o sqlite3 faz).

-- Imutabilidade: a mensagem vem como argumento do trigger.
CREATE FUNCTION custodia_bloquear(
) RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '%', TG_ARGV[0]
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS custodia_contas (
    campanha_id TEXT PRIMARY KEY,
    meta BIGINT NOT NULL CHECK (meta > 0),
    prazo_fim TEXT NOT NULL,
    saldo_retido BIGINT NOT NULL DEFAULT 0 CHECK (saldo_retido >= 0),
    criada_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    empreendedor_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_custodia_prazos ON custodia_contas (prazo_fim);

CREATE TABLE IF NOT EXISTS custodia_movimentacoes (
    movimentacao_id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    aporte_id TEXT,
    tipo TEXT NOT NULL CHECK (tipo IN ('RETENCAO', 'LIBERACAO', 'DEVOLUCAO', 'TAXA')),
    valor BIGINT NOT NULL CHECK (valor > 0),
    criada_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_custodia_retencao_aporte
ON custodia_movimentacoes (aporte_id) WHERE tipo = 'RETENCAO';

CREATE UNIQUE INDEX IF NOT EXISTS ux_custodia_devolucao_aporte
ON custodia_movimentacoes (aporte_id) WHERE tipo = 'DEVOLUCAO';

CREATE UNIQUE INDEX IF NOT EXISTS ux_custodia_liberacao_campanha
ON custodia_movimentacoes (campanha_id) WHERE tipo = 'LIBERACAO';

CREATE UNIQUE INDEX IF NOT EXISTS ux_custodia_taxa_campanha
ON custodia_movimentacoes (campanha_id) WHERE tipo = 'TAXA';

-- Movimentações financeiras são append-only.
CREATE TRIGGER trg_custodia_movimentacao_nao_atualizar
BEFORE UPDATE ON custodia_movimentacoes
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Movimentacoes de custodia sao imutaveis');

CREATE TRIGGER trg_custodia_movimentacao_nao_excluir
BEFORE DELETE ON custodia_movimentacoes
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Movimentacoes de custodia nao podem ser excluidas');

CREATE TABLE IF NOT EXISTS retornos_distribuicoes (
    distribuicao_id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    criada_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

-- Uma única distribuição por campanha.
CREATE UNIQUE INDEX IF NOT EXISTS ux_retornos_distribuicoes_campanha
ON retornos_distribuicoes (campanha_id);

CREATE TABLE IF NOT EXISTS custodia_investidores (
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    PRIMARY KEY (campanha_id, investidor_id),
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE TABLE IF NOT EXISTS custodia_resultados (
    campanha_id TEXT PRIMARY KEY,
    resultado TEXT NOT NULL CHECK (resultado IN ('SUCESSO', 'FALHA')),
    valor_arrecadado BIGINT NOT NULL CHECK (valor_arrecadado >= 0),
    encerrada_em TEXT NOT NULL,
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

-- Uma liquidação por campanha (a chave primária impede liquidação duplicada).
CREATE TABLE IF NOT EXISTS custodia_liquidacoes (
    campanha_id TEXT PRIMARY KEY,
    resultado TEXT NOT NULL CHECK (resultado IN ('SUCESSO', 'FALHA')),
    valor_bruto BIGINT NOT NULL CHECK (valor_bruto >= 0),
    taxa_plataforma BIGINT NOT NULL DEFAULT 0 CHECK (taxa_plataforma >= 0),
    valor_liquido BIGINT NOT NULL DEFAULT 0 CHECK (valor_liquido >= 0),
    liquidada_em TEXT NOT NULL,
    CHECK (valor_bruto = taxa_plataforma + valor_liquido OR resultado = 'FALHA'),
    FOREIGN KEY (campanha_id) REFERENCES custodia_resultados(campanha_id)
);

CREATE TABLE IF NOT EXISTS custodia_taxas (
    campanha_id TEXT PRIMARY KEY,
    valor BIGINT NOT NULL CHECK (valor >= 0),
    criada_em TEXT NOT NULL,
    FOREIGN KEY (campanha_id) REFERENCES custodia_liquidacoes(campanha_id)
);

-- Aportes necessários para calcular as participações.
CREATE TABLE IF NOT EXISTS retornos_aportes (
    aporte_id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    valor BIGINT NOT NULL CHECK (valor > 0),
    confirmado_em TEXT NOT NULL,
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE INDEX IF NOT EXISTS idx_retornos_aportes_campanha ON retornos_aportes (campanha_id);
CREATE INDEX IF NOT EXISTS idx_retornos_aportes_investidor ON retornos_aportes (investidor_id);

-- percentual_unidades usa escala de 1.000.000 (1.000.000 = 100%).
CREATE TABLE IF NOT EXISTS retornos_participacoes (
    participacao_id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    valor_aportado BIGINT NOT NULL CHECK (valor_aportado > 0),
    percentual_unidades INTEGER NOT NULL
        CHECK (percentual_unidades >= 0 AND percentual_unidades <= 1000000),
    criada_em TEXT NOT NULL,
    UNIQUE (campanha_id, investidor_id),
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE INDEX IF NOT EXISTS idx_retornos_participacoes_investidor
ON retornos_participacoes (investidor_id);

CREATE TRIGGER trg_retornos_participacoes_nao_atualizar
BEFORE UPDATE ON retornos_participacoes
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Participacoes sao imutaveis');

CREATE TRIGGER trg_retornos_participacoes_nao_excluir
BEFORE DELETE ON retornos_participacoes
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Participacoes nao podem ser excluidas');

-- Lotes financeiros de distribuição (vários por campanha).
CREATE TABLE IF NOT EXISTS retornos_lotes_distribuicao (
    lote_id TEXT PRIMARY KEY,
    campanha_id TEXT NOT NULL,
    empreendedor_id TEXT NOT NULL,
    valor_total BIGINT NOT NULL CHECK (valor_total > 0),
    distribuido_em TEXT NOT NULL,
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE INDEX IF NOT EXISTS idx_retornos_lotes_campanha
ON retornos_lotes_distribuicao (campanha_id);

CREATE TABLE IF NOT EXISTS retornos_distribuicao_itens (
    retorno_id TEXT PRIMARY KEY,
    lote_id TEXT NOT NULL,
    campanha_id TEXT NOT NULL,
    investidor_id TEXT NOT NULL,
    valor BIGINT NOT NULL CHECK (valor > 0),
    distribuido_em TEXT NOT NULL,
    UNIQUE (lote_id, investidor_id),
    FOREIGN KEY (lote_id) REFERENCES retornos_lotes_distribuicao(lote_id),
    FOREIGN KEY (campanha_id) REFERENCES custodia_contas(campanha_id)
);

CREATE INDEX IF NOT EXISTS idx_distribuicao_itens_investidor
ON retornos_distribuicao_itens (investidor_id);

CREATE INDEX IF NOT EXISTS idx_distribuicao_itens_campanha
ON retornos_distribuicao_itens (campanha_id);

-- Histórico financeiro append-only.
CREATE TRIGGER trg_lotes_distribuicao_nao_atualizar
BEFORE UPDATE ON retornos_lotes_distribuicao
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Lotes de distribuicao sao imutaveis');

CREATE TRIGGER trg_lotes_distribuicao_nao_excluir
BEFORE DELETE ON retornos_lotes_distribuicao
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Lotes de distribuicao nao podem ser excluidos');

CREATE TRIGGER trg_distribuicao_itens_nao_atualizar
BEFORE UPDATE ON retornos_distribuicao_itens
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Distribuicoes sao imutaveis');

CREATE TRIGGER trg_distribuicao_itens_nao_excluir
BEFORE DELETE ON retornos_distribuicao_itens
FOR EACH ROW EXECUTE FUNCTION custodia_bloquear('Distribuicoes nao podem ser excluidas');
