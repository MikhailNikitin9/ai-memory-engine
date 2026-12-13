-- The commit an export says it was built at: a file is compared with its content in that commit.
ALTER TABLE graph_builds ADD COLUMN built_at_commit text;
-- When the export of this checkout was built. graph_builds.built_at is no longer written: one imported graph
-- is shared by every checkout that holds the same export, each with its own build time.
ALTER TABLE checkouts ADD COLUMN graph_built_at timestamptz;
