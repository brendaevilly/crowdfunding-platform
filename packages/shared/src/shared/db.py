"""Conexão de banco independente para cada serviço.

Dois backends, escolhidos por serviço:

* **PostgreSQL / Aurora**: usado quando existe a variável ``DATABASE_URL_<SERVICO>``
  (ex.: ``DATABASE_URL_CAMPANHAS``). Cada serviço tem o seu próprio banco.
* **SQLite**: usado quando a variável não existe (desenvolvimento local e testes),
  em ``<data_dir>/<servico>.db``.

O restante do código continua escrevendo SQL com placeholders ``?`` e recebendo uma
``conn``; no PostgreSQL ela é um adaptador (``PgConnection``) com a mesma API que o
código já usa (``execute``, ``commit``, ``rollback``, ``close``, ``with``).
"""

import atexit
import contextlib
import hashlib
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Sequence
from contextlib import closing
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import psycopg
from psycopg.adapt import Loader
from psycopg.pq import TransactionStatus
from psycopg_pool import ConnectionPool

_SERVICE_RE = re.compile(r"[a-z][a-z0-9_]*")

# Exceções que cobrem os dois backends.
IntegrityErrors: tuple[type[Exception], ...] = (
    sqlite3.IntegrityError,
    psycopg.errors.IntegrityError,
)
DatabaseErrors: tuple[type[Exception], ...] = (sqlite3.Error, psycopg.Error)

# `CURRENT_TIMESTAMP` do SQLite = 'YYYY-MM-DD HH:MM:SS' em UTC, guardado como TEXT.
# No PostgreSQL reproduzimos o mesmo formato para que as comparações de texto do
# código (strftime("%Y-%m-%d %H:%M:%S")) continuem corretas.
PG_NOW_TEXT = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"


# ----------------------------------------------------------------------------- seleção


def database_url(service: str) -> str | None:
    """URL PostgreSQL do serviço (``DATABASE_URL_<SERVICO>``) ou None para SQLite."""
    _validar_servico(service)
    valor = os.environ.get(f"DATABASE_URL_{service.upper()}", "").strip()
    return valor or None


def is_postgres(service: str) -> bool:
    return database_url(service) is not None


def _validar_servico(service: str) -> None:
    if not _SERVICE_RE.fullmatch(service):
        raise ValueError("Nome de serviço inválido")


def _schema_para(data_dir: str | Path) -> str | None:
    """Isolamento por schema, só para rodar a suíte de testes contra um PostgreSQL.

    Com ``DB_SCHEMA_FROM_DATA_DIR=true`` cada ``data_dir`` (os testes usam ``tmp_path``)
    vira um schema próprio, reproduzindo o isolamento de "um arquivo SQLite por teste".
    Em produção a variável não existe e o schema é o ``public`` do banco do serviço.
    """
    if os.environ.get("DB_SCHEMA_FROM_DATA_DIR", "").lower() not in ("1", "true", "yes"):
        return None
    digest = hashlib.sha1(str(Path(data_dir).resolve()).encode()).hexdigest()[:20]
    return f"t_{digest}"


def violacao_unica(exc: BaseException, *, sqlite: str, pg_constraint: str) -> bool:
    """True se `exc` é violação de unicidade da restrição indicada, em qualquer backend.

    ``sqlite``: trecho da mensagem do SQLite (ex.: ``"kyc_verificacoes.usuario_id"``).
    ``pg_constraint``: nome da constraint/índice único no PostgreSQL.
    """
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return exc.diag.constraint_name == pg_constraint
    return sqlite in str(exc)


# ----------------------------------------------------------------------------- PostgreSQL


class _IntegralNumeric(Loader):
    """``SUM(bigint)`` e afins voltam como NUMERIC; devolve int quando o valor é inteiro.

    No SQLite o mesmo SQL já devolve int, então o resto do código não precisa mudar.
    """

    def load(self, data: Any) -> Any:
        valor = Decimal(bytes(data).decode())
        if valor.is_finite() and valor == valor.to_integral_value():
            return int(valor)
        return valor


@lru_cache(maxsize=512)
def _traduzir(sql: str) -> str:
    """Converte SQL escrito para SQLite no que o psycopg espera.

    * ``?`` -> ``%s`` e ``%`` literal -> ``%%`` (fora de literais ``'...'``);
    * ``CURRENT_TIMESTAMP`` -> texto UTC no formato do SQLite.
    """
    saida: list[str] = []
    em_literal = False
    i = 0
    while i < len(sql):
        c = sql[i]
        if c == "'":
            em_literal = not em_literal
            saida.append(c)
        elif em_literal:
            saida.append("%%" if c == "%" else c)
        elif c == "?":
            saida.append("%s")
        elif c == "%":
            saida.append("%%")
        else:
            saida.append(c)
        i += 1
    texto = "".join(saida)
    return re.sub(r"\bCURRENT_TIMESTAMP\b", PG_NOW_TEXT, texto)


class PgConnection:
    """Adaptador de conexão do pool para a API (estilo sqlite3) usada pelo código."""

    def __init__(self, pool: ConnectionPool, conn: "psycopg.Connection[Any]", key: str) -> None:
        self._pool = pool
        self._conn = conn
        self._key = key
        self._closed = False

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> "psycopg.Cursor[Any]":
        if params is None:
            return self._conn.execute(sql.replace("CURRENT_TIMESTAMP", PG_NOW_TEXT))
        return self._conn.execute(_traduzir(sql), params)

    def executemany(self, sql: str, seq: Sequence[Sequence[Any]]) -> "psycopg.Cursor[Any]":
        cursor = self._conn.cursor()
        cursor.executemany(_traduzir(sql), seq)
        return cursor

    def executescript(self, script: str) -> None:
        """Vários comandos de uma vez (sem parâmetros), na transação corrente."""
        self._conn.execute(script)

    def serialize_writers(self) -> None:
        """Equivalente ao ``BEGIN IMMEDIATE`` do SQLite: um escritor por vez neste banco.

        Usa um advisory lock de transação (liberado no commit/rollback). Desligue com
        ``DB_SERIALIZE_WRITERS=false`` depois de revisar os trechos que leem e depois
        escrevem, se quiser mais concorrência.
        """
        if os.environ.get("DB_SERIALIZE_WRITERS", "true").lower() in ("0", "false", "no"):
            return
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self._key,))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        """Devolve a conexão ao pool (descarta transação não confirmada)."""
        if self._closed:
            return
        self._closed = True
        if self._conn.info.transaction_status != TransactionStatus.IDLE:
            self._conn.rollback()
        self._pool.putconn(self._conn)

    def __del__(self) -> None:
        # O sqlite3 fecha a conexão quando o objeto é coletado; aqui devolvemos ao pool
        # para que uma conexão esquecida aberta não esgote o pool.
        with contextlib.suppress(Exception):  # interpretador encerrando / pool já fechado
            self.close()

    def __enter__(self) -> "PgConnection":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()


_pools: dict[str, ConnectionPool] = {}
_pools_lock = threading.Lock()


def _configurar(conn: "psycopg.Connection[Any]") -> None:
    conn.adapters.register_loader("numeric", _IntegralNumeric)
    conn.commit()


def _pool(service: str, url: str) -> ConnectionPool:
    with _pools_lock:
        pool = _pools.get(service)
        if pool is not None:
            return pool

        pool = ConnectionPool(
            url,
            min_size=int(os.environ.get("DB_POOL_MIN", "1")),
            max_size=int(os.environ.get("DB_POOL_MAX", "5")),
            timeout=float(os.environ.get("DB_POOL_TIMEOUT", "30")),
            kwargs={"options": "-c timezone=UTC", "application_name": f"crowdfunding-{service}"},
            configure=_configurar,
            check=ConnectionPool.check_connection,  # descarta conexões mortas (failover)
            open=True,
        )
        _pools[service] = pool
        return pool


def close_pools() -> None:
    """Fecha todos os pools (testes e desligamento ordenado)."""
    with _pools_lock:
        for pool in _pools.values():
            pool.close()
        _pools.clear()
    _migrated.clear()


atexit.register(close_pools)  # evita ruído do __del__ do pool ao encerrar o interpretador


def _open_pg(service: str, url: str, data_dir: str | Path) -> PgConnection:
    schema = _schema_para(data_dir)
    pool = _pool(service, url)
    conn = pool.getconn()
    if schema is not None:  # só na suíte de testes (DB_SCHEMA_FROM_DATA_DIR)
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.execute(f'SET search_path TO "{schema}"')
        conn.commit()
    return PgConnection(pool, conn, f"cf:{service}:{schema or 'public'}")


# ----------------------------------------------------------------------------- abertura


def open_db(
    service: str,
    data_dir: str | Path = "data",
) -> sqlite3.Connection:
    """Abre o banco exclusivo de um serviço.

    Retorna ``sqlite3.Connection`` ou, no PostgreSQL, um ``PgConnection`` com a mesma
    API (o tipo declarado é o do SQLite para não alterar as anotações do resto do código).
    """

    url = database_url(service)
    if url is not None:
        return cast("sqlite3.Connection", _open_pg(service, url, data_dir))

    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)

    db_path = directory / f"{service}.db"

    connection = sqlite3.connect(db_path)

    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection
    except Exception:
        connection.close()
        raise


def tabelas(conn: sqlite3.Connection) -> set[str]:
    """Nomes das tabelas do banco (do schema corrente, no PostgreSQL)."""
    if isinstance(conn, PgConnection):
        linhas = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        ).fetchall()
    else:
        linhas = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(linha[0]) for linha in linhas}


# ----------------------------------------------------------------------------- migrations


def listar_migrations(directory: Path) -> dict[int, Path]:
    """Arquivos ``NNN_nome.sql`` da pasta, por versão."""
    files: dict[int, Path] = {}

    for path in directory.glob("*.sql"):
        match = re.fullmatch(
            r"([0-9]+)_[a-zA-Z0-9_-]+\.sql",
            path.name,
        )

        if match is None:
            raise ValueError(f"Nome de migration inválido: {path.name}")

        version = int(match.group(1))

        if version in files:
            raise ValueError(f"Versão de migration duplicada: {version}")

        files[version] = path

    return files


def pasta_migrations_pg(directory: str | Path) -> Path:
    """``.../migrations`` (SQLite) -> ``.../migrations_pg`` (PostgreSQL)."""
    base = Path(directory)
    return base.with_name(base.name + "_pg")


_migrated: set[tuple[str, str | None, str, str]] = set()


def migrate_postgres(
    service: str,
    directory: str | Path,
    data_dir: str | Path,
    table: str = "schema_migrations",
) -> list[int]:
    """Aplica as migrations ``*_pg`` pendentes, todas numa única transação.

    Um advisory lock impede que dois processos migrem o mesmo banco ao mesmo tempo
    (ex.: vários serviços subindo juntos). Depois da primeira checagem, o processo
    não consulta o banco de novo para o mesmo diretório.
    """
    pasta = pasta_migrations_pg(directory)
    if not pasta.is_dir():
        raise FileNotFoundError(f"Pasta de migrations PostgreSQL não encontrada: {pasta}")

    schema = _schema_para(data_dir)
    chave = (service, schema, str(pasta), table)
    if chave in _migrated:
        return []

    files = listar_migrations(pasta)
    applied_now: list[int] = []

    with closing(open_db(service, data_dir)) as connection:
        conn = cast("PgConnection", connection)
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (f"cf-migrate:{service}",))
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                version INTEGER PRIMARY KEY,
                filename TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT {PG_NOW_TEXT}
            )
            """
        )
        applied = dict(conn.execute(f"SELECT version, filename FROM {table}").fetchall())

        try:
            for version, path in sorted(files.items()):
                if version in applied:
                    if applied[version] != path.name:
                        raise ValueError(f"Versão {version} já usada por outro arquivo")
                    continue

                conn.executescript(path.read_text(encoding="utf-8"))
                conn.execute(
                    f"INSERT INTO {table} (version, filename) VALUES (?, ?)",
                    (version, path.name),
                )
                applied_now.append(version)
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    _migrated.add(chave)
    return applied_now


def migrate(
    service: str,
    migrations_dir: str | Path,
    data_dir: str | Path = "data",
) -> list[int]:
    """Executa migrations pendentes em ordem de versão.

    No PostgreSQL usa a pasta irmã ``<migrations_dir>_pg``.
    """

    directory = Path(migrations_dir)

    if not directory.is_dir():
        raise FileNotFoundError(f"Pasta de migrations não encontrada: {directory}")

    if is_postgres(service):
        return migrate_postgres(service, directory, data_dir)

    files = listar_migrations(directory)

    applied_now = []

    with closing(open_db(service, data_dir)) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                filename TEXT NOT NULL,
                applied_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.commit()

        applied = {
            row[0]: row[1]
            for row in connection.execute("SELECT version, filename FROM schema_migrations")
        }

        for version, path in sorted(files.items()):
            if version in applied:
                if applied[version] != path.name:
                    raise ValueError(f"Versão {version} já usada por outro arquivo")
                continue

            script = path.read_text(encoding="utf-8")
            filename = path.name.replace("'", "''")

            try:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + script
                    + "\nINSERT INTO schema_migrations "
                    + "(version, filename) VALUES "
                    + f"({version}, '{filename}');\n"
                    + "COMMIT;"
                )
            except Exception:
                connection.rollback()
                raise

            applied_now.append(version)

    return applied_now


# ----------------------------------------------------------------------------- transação


def transaction[T](
    fn: Callable[[sqlite3.Connection], T],
    service: str,
    data_dir: str | Path = "data",
) -> T:
    """Executa uma operação com commit ou rollback.

    SQLite: ``BEGIN IMMEDIATE``. PostgreSQL: advisory lock por banco (mesma semântica de
    "um escritor por vez"), mais o commit/rollback normal.
    """

    with closing(open_db(service, data_dir)) as connection:
        try:
            if isinstance(connection, PgConnection):
                connection.serialize_writers()
            else:
                connection.execute("BEGIN IMMEDIATE")
            result = fn(connection)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
