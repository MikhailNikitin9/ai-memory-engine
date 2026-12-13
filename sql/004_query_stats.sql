-- What a query returned and who asked, for usage statistics. Older rows keep NULLs and are still counted.
ALTER TABLE query_log
    ADD COLUMN match     text,
    ADD COLUMN total_ms  real,
    ADD COLUMN rerank_ms real,
    ADD COLUMN session   text,
    ADD COLUMN client    text;

CREATE INDEX query_log_project_at ON query_log (project_id, at);
CREATE INDEX query_log_session ON query_log (session) WHERE session IS NOT NULL;
