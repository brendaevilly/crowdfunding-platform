# Rodando em Aurora / RDS PostgreSQL

Cada microsserviço tem seu próprio banco e seu próprio usuário no mesmo cluster. O código
escolhe o backend pela variável `DATABASE_URL_<SERVICO>` (`shared/db.py`): sem a variável,
SQLite em `data/`; com ela, PostgreSQL.

## 1. Rede (uma vez)

1. No console EC2, anote o ID do security group da instância (aba **Segurança**, `sg-...`).
2. No security group do cluster (RDS → seu cluster → **Grupos de segurança de VPC**), adicione
   uma **regra de entrada**: tipo PostgreSQL, porta 5432, origem = o security group da EC2.
3. Mantenha **Acesso público = Não**. EC2 e cluster ficam na mesma VPC.
4. Teste da EC2: `psql "host=ENDPOINT-GRAVADOR dbname=postgres user=postgres sslmode=require"`.
   Timeout = security group/VPC; erro de senha = credenciais.

Use o endpoint **Gravador** do cluster (`database-1.cluster-xxxx...`), não o da instância.

## 2. Bancos e usuários (uma vez)

Da EC2, como administrador do cluster:

```bash
psql "host=ENDPOINT-GRAVADOR dbname=postgres user=postgres sslmode=require" \
  -v pw_identidade="$(openssl rand -hex 16)" -v pw_campanhas="..." -v pw_aportes="..." \
  -v pw_custodia_retornos="..." -v pw_notificacao="..." -v pw_broker="..." \
  -f scripts/aurora_setup.sql
```

Guarde as 6 senhas (idealmente no AWS Secrets Manager). O script cria `cf_<servico>` com
dono `cf_<servico>_user`, collation `C` e sem acesso para `PUBLIC`.

## 3. Configuração dos serviços

Crie `.env` na EC2 (`chmod 600 .env`, fora do git) com as seis `DATABASE_URL_*` do
`.env.example`, mais `JWT_SECRET` e `KYC_HASH_SECRET` próprios. Use `?sslmode=require` e
URL-encode de senhas com caracteres especiais.

```bash
cd crowdfunding-platform
uv sync --all-packages
set -a; . ./.env; set +a
uv run python scripts/migrate_db.py     # deve imprimir "ok" para os 6 serviços
uv run python scripts/dev.py up
uv run python scripts/seed_demo.py      # opcional: dados de demonstração
```

Os dados antigos em `data/*.db` **não** são migrados: use o seed ou recadastre.

## 4. Subir como serviço (systemd)

`/etc/systemd/system/crowdfunding.service`:

```ini
[Unit]
Description=Crowdfunding (microsservicos)
After=network-online.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/crowdfunding-platform
EnvironmentFile=/home/ubuntu/crowdfunding-platform/.env
ExecStart=/home/ubuntu/.local/bin/uv run python scripts/dev.py up
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now crowdfunding
```

(ajuste `User` e os caminhos; confira `which uv`). Libere no security group da EC2 apenas a
porta do gateway (3000) para quem precisa acessá-lo.

## 4.1 Acessar o frontend pela internet

O frontend é servido pelo gateway (`/`, `/login.html`, `/static/app.js`) e chama a API por
caminhos relativos (`/api/...`), então funciona em qualquer endereço. Por padrão o gateway
escuta só em `127.0.0.1`; os demais serviços **nunca** saem de localhost (o launcher força
isso), porque confiam no cabeçalho `x-user-id` que o gateway injeta.

**Opção A, direto na porta 3000** (mais simples, HTTP sem criptografia):

1. No `.env`: `GATEWAY_HOST=0.0.0.0` e `PUBLIC_URL=http://IP-PUBLICO-DA-EC2:3000`.
2. Security group da EC2: regra de entrada TCP 3000 (origem `0.0.0.0/0` ou só o seu IP).
3. Reinicie o serviço. Acesse `http://IP-PUBLICO-DA-EC2:3000`.

**Opção B, Nginx na frente** (recomendada; permite HTTPS e deixa o gateway em localhost):

```bash
sudo apt install -y nginx
sudo tee /etc/nginx/sites-available/crowdfunding >/dev/null <<'CONF'
server {
    listen 80;
    server_name _;            # troque pelo seu domínio, se tiver
    client_max_body_size 10m;

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
CONF
sudo ln -sf /etc/nginx/sites-available/crowdfunding /etc/nginx/sites-enabled/crowdfunding
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

Security group da EC2: libere 80 (e 443 com HTTPS); **não** libere a 3000. O limite de
requisições do gateway usa o IP do cliente; o uvicorn lê o `X-Forwarded-For` do Nginx
porque ele roda na mesma máquina (127.0.0.1), então cada usuário tem o seu limite.

HTTPS: com um domínio apontando para o IP da EC2, `sudo apt install -y certbot python3-certbot-nginx`
e `sudo certbot --nginx -d seu.dominio`. Sem HTTPS, senhas e o token de login trafegam sem
criptografia: use só para demonstração.

## 5. O que muda no comportamento

| Assunto | SQLite | PostgreSQL |
|---|---|---|
| Escritas concorrentes | `BEGIN IMMEDIATE` | advisory lock por banco em `transaction()` (mesma semântica; `DB_SERIALIZE_WRITERS=false` desliga) |
| Conexões | uma por chamada | pool por processo (`DB_POOL_MAX`, padrão 5) |
| Migrations | `migrations/` (histórico) | `migrations_pg/` (baseline `001`), aplicadas numa transação com lock |
| Valores em centavos | `INTEGER` (64 bits) | `BIGINT` |
| Datas | `TEXT` `YYYY-MM-DD HH:MM:SS` (UTC) | idem (`TEXT`; `CURRENT_TIMESTAMP` é traduzido) |
| `meta_atingida` | coluna gerada | não existe (é property de domínio) |

Conexões no cluster: `processos x DB_POOL_MAX`. Confira `max_connections` do tamanho de
instância escolhido; em instância pequena reduza `DB_POOL_MAX` para 2 ou 3.

## 6. Testes contra PostgreSQL

A suíte padrão roda em SQLite. Para rodá-la também em PostgreSQL (use um servidor
descartável, nunca o Aurora de produção):

```bash
for s in identidade campanhas aportes custodia_retornos notificacao broker; do
  createdb -h HOST -U postgres --template=template0 --lc-collate=C --lc-ctype=C cf_$s
  export DATABASE_URL_$(echo $s | tr a-z A-Z)="postgresql://postgres@HOST:5432/cf_$s"
done
export DB_SCHEMA_FROM_DATA_DIR=true   # um schema por teste, como "um arquivo SQLite por teste"
export DB_POOL_MAX=20
uv run python -m pytest -m "not e2e"
```

Os testes e2e e `scripts/trace.py` leem os arquivos SQLite diretamente e continuam
exclusivos do SQLite.

## 7. Adicionar uma migration

Crie o arquivo nas duas pastas com o mesmo número: `migrations/` (SQL do SQLite) e
`migrations_pg/` (SQL do PostgreSQL). Use `BIGINT` para dinheiro, `ON CONFLICT DO NOTHING`
em vez de `INSERT OR IGNORE` e `RETURNING id` em vez de `lastrowid`.
