-- Cria um banco e um usuário por microsserviço no Aurora/RDS PostgreSQL.
--
-- Rode UMA vez, conectado como administrador (o usuário "postgres" do cluster), a partir
-- da EC2. As senhas entram por variáveis do psql, nunca no arquivo:
--
--   psql "host=SEU-ENDPOINT-DO-CLUSTER dbname=postgres user=postgres sslmode=require" \
--     -v pw_identidade="..." -v pw_campanhas="..." -v pw_aportes="..." \
--     -v pw_custodia_retornos="..." -v pw_notificacao="..." -v pw_broker="..." \
--     -f scripts/aurora_setup.sql
--
-- Cada banco usa collation "C" (comparação de texto byte a byte, como no SQLite), o que
-- mantém corretas as comparações das datas guardadas como texto 'YYYY-MM-DD HH:MM:SS'.
-- No Aurora/RDS o administrador não é superusuário: precisa ser membro do papel dono
-- do banco antes de criá-lo (por isso o GRANT ... TO postgres).

\set ON_ERROR_STOP on

-- identidade -----------------------------------------------------------------
CREATE ROLE cf_identidade_user LOGIN PASSWORD :'pw_identidade';
GRANT cf_identidade_user TO postgres;
CREATE DATABASE cf_identidade OWNER cf_identidade_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_identidade FROM PUBLIC;

-- campanhas ------------------------------------------------------------------
CREATE ROLE cf_campanhas_user LOGIN PASSWORD :'pw_campanhas';
GRANT cf_campanhas_user TO postgres;
CREATE DATABASE cf_campanhas OWNER cf_campanhas_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_campanhas FROM PUBLIC;

-- aportes --------------------------------------------------------------------
CREATE ROLE cf_aportes_user LOGIN PASSWORD :'pw_aportes';
GRANT cf_aportes_user TO postgres;
CREATE DATABASE cf_aportes OWNER cf_aportes_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_aportes FROM PUBLIC;

-- custodia_retornos ----------------------------------------------------------
CREATE ROLE cf_custodia_retornos_user LOGIN PASSWORD :'pw_custodia_retornos';
GRANT cf_custodia_retornos_user TO postgres;
CREATE DATABASE cf_custodia_retornos OWNER cf_custodia_retornos_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_custodia_retornos FROM PUBLIC;

-- notificacao ----------------------------------------------------------------
CREATE ROLE cf_notificacao_user LOGIN PASSWORD :'pw_notificacao';
GRANT cf_notificacao_user TO postgres;
CREATE DATABASE cf_notificacao OWNER cf_notificacao_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_notificacao FROM PUBLIC;

-- broker ---------------------------------------------------------------------
CREATE ROLE cf_broker_user LOGIN PASSWORD :'pw_broker';
GRANT cf_broker_user TO postgres;
CREATE DATABASE cf_broker OWNER cf_broker_user
    TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE cf_broker FROM PUBLIC;

-- Cada usuário é dono do próprio banco (e do schema public dele, pois o banco foi criado
-- com ele como dono no PostgreSQL 15+). Nenhum serviço enxerga o banco de outro.
