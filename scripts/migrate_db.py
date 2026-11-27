#!/usr/bin/env python3
"""Aplica as migrations de todos os serviços no PostgreSQL e confere a conexão.

Use no primeiro deploy (e a cada versão com migrations novas) ANTES de subir os serviços:

    set -a; . ./.env; set +a
    uv run python scripts/migrate_db.py            # todos os serviços configurados
    uv run python scripts/migrate_db.py aportes    # só um

Serviços sem DATABASE_URL_<SERVICO> são ignorados (continuam em SQLite).
"""

from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path

from shared.db import close_pools, is_postgres, migrate, open_db
from shared.messaging_schema import install_messaging_schema

RAIZ = Path(__file__).resolve().parent.parent
SERVICOS = ("identidade", "campanhas", "aportes", "custodia_retornos", "notificacao", "broker")
COM_MESSAGING = {"identidade", "campanhas", "aportes", "custodia_retornos", "notificacao"}


def migrar(servico: str) -> None:
    pasta = RAIZ / "apps" / servico / "migrations"
    aplicadas = migrate(servico, pasta)
    if servico in COM_MESSAGING:
        aplicadas += install_messaging_schema(servico)
    with closing(open_db(servico)) as conn:
        usuario, banco = conn.execute("SELECT current_user, current_database()").fetchone()
    estado = f"aplicadas {aplicadas}" if aplicadas else "já estava atualizado"
    print(f"ok  {servico:<18} banco={banco} usuario={usuario}  ({estado})")


def main(argv: list[str]) -> int:
    alvos = argv or list(SERVICOS)
    desconhecidos = [s for s in alvos if s not in SERVICOS]
    if desconhecidos:
        print(f"serviço(s) desconhecido(s): {', '.join(desconhecidos)}", file=sys.stderr)
        return 2

    falhas = 0
    for servico in alvos:
        if not is_postgres(servico):
            print(f"--  {servico:<18} sem DATABASE_URL_{servico.upper()} (SQLite), ignorado")
            continue
        try:
            migrar(servico)
        except Exception as exc:
            falhas += 1
            print(f"ERRO {servico}: {exc}", file=sys.stderr)
    close_pools()
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
