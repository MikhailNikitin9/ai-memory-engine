CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE projects (
    id          serial PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    description text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE checkouts (
    id         serial PRIMARY KEY,
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    root       text NOT NULL UNIQUE,
    head       text NOT NULL DEFAULT '',
    seen_at    timestamptz NOT NULL DEFAULT now()
);

-- A file is its content: identical files in any checkout share one row, its chunks and vectors.
CREATE TABLE files (
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    hash       text NOT NULL,
    kind       text NOT NULL,
    status     text NOT NULL CHECK (status IN ('current', 'history')),
    indexer    integer NOT NULL,
    indexed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, hash)
);

CREATE TABLE checkout_files (
    project_id  integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    checkout_id integer NOT NULL REFERENCES checkouts (id) ON DELETE CASCADE,
    path        text NOT NULL,
    hash        text NOT NULL,
    PRIMARY KEY (checkout_id, path),
    FOREIGN KEY (project_id, hash) REFERENCES files (project_id, hash)
);
CREATE INDEX checkout_files_hash ON checkout_files (project_id, hash);

CREATE TABLE chunks (
    id            bigserial PRIMARY KEY,
    project_id    integer NOT NULL,
    file_hash     text NOT NULL,
    ord           integer NOT NULL,
    line_start    integer NOT NULL,
    line_end      integer NOT NULL,
    heading_trail text NOT NULL,
    text          text NOT NULL,
    text_hash     text NOT NULL,
    tsv           tsvector NOT NULL,
    tags          text[] NOT NULL DEFAULT '{}',
    FOREIGN KEY (project_id, file_hash) REFERENCES files (project_id, hash) ON DELETE CASCADE
);
CREATE INDEX chunks_file ON chunks (project_id, file_hash);
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX chunks_text_hash ON chunks (text_hash);

CREATE TABLE identifiers (
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    token      text NOT NULL,
    chunk_id   bigint NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    n          integer NOT NULL DEFAULT 1,
    PRIMARY KEY (chunk_id, token)
);
CREATE INDEX identifiers_trgm ON identifiers USING gin (token gin_trgm_ops);
CREATE INDEX identifiers_token ON identifiers (project_id, token);

CREATE TABLE embeddings (
    chunk_text_hash text NOT NULL,
    provider_id     text NOT NULL,
    vec             vector(1024) NOT NULL,
    PRIMARY KEY (chunk_text_hash, provider_id)
);

CREATE TABLE graph_builds (
    id          serial PRIMARY KEY,
    project_id  integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    source_hash text NOT NULL,
    built_at    timestamptz,
    imported_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE graph_nodes (
    id         bigserial PRIMARY KEY,
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    build_id   integer NOT NULL REFERENCES graph_builds (id) ON DELETE CASCADE,
    key        text NOT NULL,
    label      text NOT NULL DEFAULT '',
    kind       text NOT NULL DEFAULT '',
    path       text,
    file_hash  text,
    UNIQUE (build_id, key)
);

CREATE TABLE graph_edges (
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    build_id   integer NOT NULL REFERENCES graph_builds (id) ON DELETE CASCADE,
    src        bigint NOT NULL REFERENCES graph_nodes (id) ON DELETE CASCADE,
    dst        bigint NOT NULL REFERENCES graph_nodes (id) ON DELETE CASCADE,
    relation   text NOT NULL,
    confidence text NOT NULL DEFAULT ''
);
CREATE INDEX graph_edges_src ON graph_edges (src);
CREATE INDEX graph_edges_dst ON graph_edges (dst);

CREATE TABLE symbols (
    id         bigserial PRIMARY KEY,
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    build_id   integer REFERENCES graph_builds (id) ON DELETE CASCADE,
    name       text NOT NULL,
    kind       text NOT NULL DEFAULT '',
    path       text NOT NULL,
    line       integer
);
CREATE INDEX symbols_trgm ON symbols USING gin (name gin_trgm_ops);

CREATE TABLE decisions (
    id         bigserial PRIMARY KEY,
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    date       date,
    status     text NOT NULL DEFAULT '',
    title      text NOT NULL,
    refs       text[] NOT NULL DEFAULT '{}',
    chunk_id   bigint REFERENCES chunks (id) ON DELETE SET NULL
);

CREATE TABLE sessions (
    id          bigserial PRIMARY KEY,
    project_id  integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    checkout_id integer REFERENCES checkouts (id) ON DELETE SET NULL,
    agent       text NOT NULL DEFAULT '',
    started_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE memory_notes (
    id         bigserial PRIMARY KEY,
    project_id integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    session_id bigint REFERENCES sessions (id) ON DELETE SET NULL,
    text       text NOT NULL CHECK (octet_length(text) <= 1024),
    task       text,
    branch     text,
    commit     text,
    files      text[] NOT NULL DEFAULT '{}',
    expires    timestamptz,
    pinned     boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE query_log (
    id          bigserial PRIMARY KEY,
    project_id  integer NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    checkout_id integer REFERENCES checkouts (id) ON DELETE SET NULL,
    at          timestamptz NOT NULL DEFAULT now(),
    config      jsonb NOT NULL,
    leg_ms      jsonb NOT NULL,
    hits        integer NOT NULL,
    out_tokens  integer NOT NULL
);
