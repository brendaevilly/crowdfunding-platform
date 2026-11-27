-- Baseline PostgreSQL do serviço identidade (equivale às migrations SQLite 001-002).

CREATE TABLE IF NOT EXISTS contas_usuarios (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    perfil TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDENTE',
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    atualizado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);

CREATE INDEX IF NOT EXISTS idx_contas_usuarios_email ON contas_usuarios (email);

CREATE TABLE IF NOT EXISTS kyc_verificacoes (
    id TEXT PRIMARY KEY,
    usuario_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDENTE'
        CHECK (status IN ('PENDENTE', 'APROVADA', 'REPROVADA', 'EXPIRADA')),
    documento_tipo TEXT,
    documento_hash TEXT,
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    atualizado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    FOREIGN KEY (usuario_id) REFERENCES contas_usuarios(id)
);

-- No máximo uma verificação pendente por usuário.
CREATE UNIQUE INDEX IF NOT EXISTS idx_kyc_pendente_usuario
ON kyc_verificacoes (usuario_id)
WHERE status = 'PENDENTE';

CREATE INDEX IF NOT EXISTS idx_kyc_usuario ON kyc_verificacoes (usuario_id);

-- Verificações aprovadas são imutáveis (não podem ser alteradas nem excluídas).
CREATE FUNCTION kyc_aprovada_imutavel() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Verificacao APROVADA nao pode ser excluida'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RAISE EXCEPTION 'Verificacao APROVADA e imutavel'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_kyc_aprovada_imutavel
BEFORE UPDATE OR DELETE ON kyc_verificacoes
FOR EACH ROW WHEN (OLD.status = 'APROVADA')
EXECUTE FUNCTION kyc_aprovada_imutavel();

-- Processamento inicial por usuarioId, independentemente do eventId.
CREATE TABLE IF NOT EXISTS kyc_usuarios_inicializados (
    usuario_id TEXT PRIMARY KEY,
    criado_em TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    FOREIGN KEY (usuario_id) REFERENCES contas_usuarios(id)
);
