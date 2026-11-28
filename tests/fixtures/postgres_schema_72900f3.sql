-- The postgres schema `apply_schema` made as of core 72900f3, before the place for deleted
-- bytes; `{schema}` and `{role}` are filled as `apply_schema` fills them.
CREATE SCHEMA {schema};
SET LOCAL search_path TO {schema};
CREATE SEQUENCE write_order;
CREATE TABLE nodes (id text PRIMARY KEY, type text NOT NULL, name text NOT NULL, parent text,
  doc text NOT NULL, write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX nodes_parent ON nodes (parent);
CREATE TABLE items (
  id text COLLATE "C" PRIMARY KEY, kind text NOT NULL, scope text NOT NULL, key text,
  status text NOT NULL, tombstoned boolean NOT NULL, created_at text COLLATE "C" NOT NULL,
  doc text COLLATE "C" NOT NULL, write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX items_scope ON items (scope);
CREATE INDEX items_kind_key ON items (kind, key);
-- seq is the head's plus one, under the write lock, never a sequence's (events.md §2); one
-- successor per entry (storage.md §3.6).
CREATE TABLE audit (seq bigint PRIMARY KEY, ts text NOT NULL, hash text NOT NULL UNIQUE,
  prev_hash text NOT NULL UNIQUE, doc text NOT NULL);
-- Append-only twice (events.md §4 item 1): this trigger, which refuses every role, and the
-- grants below, since the tables' owner can set a trigger aside.
CREATE FUNCTION audit_refuse() RETURNS trigger LANGUAGE plpgsql
  AS $$BEGIN RAISE EXCEPTION 'audit is append-only'; END$$;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit
  FOR EACH STATEMENT EXECUTE FUNCTION audit_refuse();
CREATE TABLE tokens (id text PRIMARY KEY, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE proposals (id text PRIMARY KEY, status text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE throttle (surface text NOT NULL, bucket_key text COLLATE "C" NOT NULL,
  window_key text COLLATE "C" NOT NULL, count integer NOT NULL,
  PRIMARY KEY (surface, bucket_key, window_key));
CREATE TABLE user_grants (sub text PRIMARY KEY, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE agent_registrations (client_id text NOT NULL, sub text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'), PRIMARY KEY (client_id, sub));
CREATE TABLE config (key text PRIMARY KEY, value text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE challenges (id text PRIMARY KEY, spent boolean NOT NULL DEFAULT false,
  expires_at text COLLATE "C" NOT NULL, doc text NOT NULL);
CREATE INDEX challenges_expiry ON challenges (expires_at);
CREATE TABLE credentials (id text PRIMARY KEY, person text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX credentials_person ON credentials (person);
CREATE TABLE uploads (id text PRIMARY KEY, principal text NOT NULL, doc text NOT NULL,
  bytes_spent boolean NOT NULL DEFAULT false, item_spent boolean NOT NULL DEFAULT false,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX uploads_principal ON uploads (principal);
CREATE TABLE spent_grants (sig_hash text PRIMARY KEY, expires_at text COLLATE "C" NOT NULL);
-- The container's role holds only what the methods need, and no other role holds anything here:
-- a new schema grants nothing to PUBLIC, but a new function is PUBLIC's to execute.
REVOKE ALL ON FUNCTION audit_refuse() FROM PUBLIC;
GRANT USAGE ON SCHEMA {schema} TO {role};
GRANT USAGE ON SEQUENCE write_order TO {role};
GRANT SELECT, INSERT ON audit TO {role};
GRANT SELECT, INSERT, UPDATE ON nodes, items, tokens, proposals, user_grants,
  agent_registrations, config, credentials, uploads TO {role};
GRANT SELECT, INSERT, UPDATE, DELETE ON throttle, challenges TO {role};
GRANT SELECT, INSERT, DELETE ON spent_grants TO {role};
