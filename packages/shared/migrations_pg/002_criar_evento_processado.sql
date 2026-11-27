CREATE TABLE IF NOT EXISTS evento_processado (
    chave TEXT PRIMARY KEY,
    processed_at TEXT NOT NULL
        DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);
