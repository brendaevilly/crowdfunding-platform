"""Backend PostgreSQL do shared.db.

Os testes de tradução e de estrutura rodam sempre. Os de integração só rodam quando
há um PostgreSQL configurado (``DATABASE_URL_APORTES`` e ``DB_SCHEMA_FROM_DATA_DIR=true``),
como descrito no README, seção "Rodando contra PostgreSQL".
"""

import sqlite3
import threading
from pathlib import Path

import pytest

from shared import db
from shared.db import (
    IntegrityErrors,
    _traduzir,
    database_url,
    is_postgres,
    listar_migrations,
    open_db,
    pasta_migrations_pg,
    transaction,
    violacao_unica,
)
from shared.messaging_schema import MIGRATIONS_DIR as MESSAGING_DIR

RAIZ = Path(__file__).resolve().parents[1]
APPS = ("aportes", "broker", "campanhas", "custodia_retornos", "identidade", "notificacao")

precisa_postgres = pytest.mark.skipif(
    not is_postgres("aportes"), reason="requer DATABASE_URL_APORTES (PostgreSQL)"
)


# ----------------------------------------------------------------------------- sem banco


def test_traducao_de_placeholders() -> None:
    assert _traduzir("SELECT * FROM t WHERE a = ? AND b = ?") == (
        "SELECT * FROM t WHERE a = %s AND b = %s"
    )


def test_traducao_preserva_interrogacao_e_porcentagem_em_literais() -> None:
    sql = "SELECT '?' , '100%' FROM t WHERE nome LIKE 'a%' AND id = ?"
    assert _traduzir(sql) == "SELECT '?' , '100%%' FROM t WHERE nome LIKE 'a%%' AND id = %s"


def test_traducao_de_porcentagem_fora_de_literal_e_modulo() -> None:
    assert _traduzir("SELECT a % ? FROM t") == "SELECT a %% %s FROM t"


def test_traducao_de_current_timestamp_usa_formato_do_sqlite() -> None:
    sql = _traduzir("UPDATE t SET publicado_em = CURRENT_TIMESTAMP WHERE id = ?")
    assert "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')" in sql
    assert "CURRENT_TIMESTAMP" not in sql


def test_database_url_por_servico(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL_CAMPANHAS", raising=False)
    assert database_url("campanhas") is None
    assert not is_postgres("campanhas")

    monkeypatch.setenv("DATABASE_URL_CAMPANHAS", "postgresql://u:p@h/db")
    assert database_url("campanhas") == "postgresql://u:p@h/db"
    assert is_postgres("campanhas")


def test_database_url_rejeita_nome_invalido() -> None:
    with pytest.raises(ValueError):
        database_url("Campanhas; DROP")


def test_pasta_migrations_pg() -> None:
    assert pasta_migrations_pg("/x/apps/aportes/migrations") == Path(
        "/x/apps/aportes/migrations_pg"
    )


@pytest.mark.parametrize("app", APPS)
def test_todo_servico_tem_migrations_pg_validas(app: str) -> None:
    sqlite = RAIZ / "apps" / app / "migrations"
    pg = pasta_migrations_pg(sqlite)
    assert pg.is_dir(), f"falta {pg}"
    versoes = listar_migrations(pg)
    assert versoes, f"{pg} sem migrations"
    for caminho in versoes.values():
        texto = caminho.read_text(encoding="utf-8")
        assert "AUTOINCREMENT" not in texto
        assert "RAISE(ABORT," not in texto
        assert "INTEGER NOT NULL CHECK (valor" not in texto  # valores em centavos: BIGINT


def test_messaging_tem_migrations_pg() -> None:
    assert set(listar_migrations(pasta_migrations_pg(MESSAGING_DIR))) == {1, 2}


# ----------------------------------------------------------------------------- com PostgreSQL


@precisa_postgres
def test_migrations_de_messaging_sao_idempotentes(tmp_path: Path) -> None:
    from shared.messaging_schema import install_messaging_schema

    assert install_messaging_schema("aportes", tmp_path) == [1, 2]
    assert install_messaging_schema("aportes", tmp_path) == []

    db._migrated.clear()  # simula novo processo: decide pelo que está gravado no banco
    assert install_messaging_schema("aportes", tmp_path) == []


@precisa_postgres
def test_migrations_do_servico_aplicam_e_criam_tabelas(tmp_path: Path) -> None:
    from aportes.repository import inicializar_banco
    from shared.db import tabelas

    inicializar_banco(tmp_path)

    conn = open_db("aportes", tmp_path)
    try:
        nomes = tabelas(conn)
    finally:
        conn.close()

    assert {"aporte", "aporte_custodia", "outbox_evento", "evento_processado"} <= nomes


@precisa_postgres
def test_valores_em_centavos_acima_de_32_bits_e_soma_volta_como_int(tmp_path: Path) -> None:
    from aportes.repository import inicializar_banco

    inicializar_banco(tmp_path)
    grande = 5_000_000_000  # R$ 50 milhões em centavos: estoura INTEGER de 32 bits

    def operacao(conn: sqlite3.Connection) -> object:
        conn.execute(
            "INSERT INTO aporte (id, campanha_id, investidor_id, valor) VALUES (?, ?, ?, ?)",
            ("a1", "c1", "i1", grande),
        )
        return conn.execute("SELECT COALESCE(SUM(valor), 0) FROM aporte").fetchone()[0]

    total = transaction(operacao, "aportes", tmp_path)

    assert total == grande
    assert type(total) is int


@precisa_postgres
def test_transacoes_concorrentes_sao_serializadas(tmp_path: Path) -> None:
    """Equivale ao BEGIN IMMEDIATE: ler e depois escrever não perde atualizações."""

    def criar(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE contador (n INTEGER NOT NULL)")
        conn.execute("INSERT INTO contador (n) VALUES (0)")

    transaction(criar, "aportes", tmp_path)

    def incrementar(conn: sqlite3.Connection) -> None:
        n = conn.execute("SELECT n FROM contador").fetchone()[0]
        conn.execute("UPDATE contador SET n = ?", (n + 1,))

    def trabalhador() -> None:
        for _ in range(25):
            transaction(incrementar, "aportes", tmp_path)

    threads = [threading.Thread(target=trabalhador) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    def ler(conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT n FROM contador").fetchone()[0])

    assert transaction(ler, "aportes", tmp_path) == 100


@precisa_postgres
def test_violacao_unica_identifica_a_constraint(tmp_path: Path) -> None:
    from aportes.repository import inicializar_banco

    inicializar_banco(tmp_path)
    sql = "INSERT INTO investidor_verificado (investidor_id) VALUES (?)"

    def inserir(conn: sqlite3.Connection) -> None:
        conn.execute(sql, ("i1",))

    transaction(inserir, "aportes", tmp_path)

    with pytest.raises(IntegrityErrors) as erro:
        transaction(inserir, "aportes", tmp_path)

    assert violacao_unica(
        erro.value,
        sqlite="investidor_verificado.investidor_id",
        pg_constraint="investidor_verificado_pkey",
    )
    assert not violacao_unica(erro.value, sqlite="outra.coluna", pg_constraint="outra_pkey")
