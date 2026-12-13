-- A checkout sees its own graph and decision log: the build made from the export in that checkout.
ALTER TABLE checkouts ADD COLUMN graph_build_id integer REFERENCES graph_builds (id) ON DELETE SET NULL;
ALTER TABLE checkouts ADD COLUMN decisions_hash text;
CREATE UNIQUE INDEX graph_builds_hash ON graph_builds (project_id, source_hash);

ALTER TABLE graph_nodes ADD COLUMN line integer;
CREATE INDEX graph_edges_build ON graph_edges (build_id);

ALTER TABLE symbols ADD COLUMN node_id bigint REFERENCES graph_nodes (id) ON DELETE CASCADE;
CREATE INDEX symbols_name ON symbols (build_id, lower(name));

ALTER TABLE decisions ADD COLUMN source_hash text NOT NULL DEFAULT '';
CREATE INDEX decisions_chunk ON decisions (chunk_id);
