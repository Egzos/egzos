-- Copyright 2026 Ali Sasanian
-- SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
-- Read only. An upper bound of what the first run of v0.7 §AW could record (storage.md §4): it
-- counts every removed file no live item names, whoever saved it, approved or not, agents' files
-- already on their 30 days and staged ones included. The exact figures: `egzoscore deleted count`.
BEGIN READ ONLY;
SET LOCAL search_path = egzos;
WITH removed AS (
  SELECT id, doc::jsonb #>> '{content,sha256}' AS sha,
         coalesce((doc::jsonb #>> '{content,size}')::bigint, 0) AS size,
         doc::jsonb #>> '{lifecycle,updated_at}' AS removed_at
  FROM items WHERE kind = 'artifact' AND tombstoned
    AND doc::jsonb #>> '{content,sha256}' ~ '^[0-9a-f]{64}$'),
live AS (SELECT DISTINCT doc::jsonb #>> '{content,sha256}' AS sha FROM items
         WHERE NOT tombstoned AND doc::jsonb #>> '{content,sha256}' IS NOT NULL),
cand AS (SELECT r.* FROM removed r WHERE NOT EXISTS (SELECT 1 FROM live l WHERE l.sha = r.sha)),
addr AS (SELECT sha, max(size) AS size, max(removed_at) AS last FROM cand GROUP BY sha),
waiting AS (SELECT a.* FROM addr a JOIN deleted_blobs d ON d.sha256 = a.sha AND NOT d.purged)
SELECT (SELECT count(*) FROM cand) AS files_at_most,
       (SELECT count(*) FROM addr) AS addresses_at_most,
       (SELECT coalesce(sum(size), 0) FROM addr) AS bytes_at_most,
       (SELECT count(*) FROM waiting) AS addresses_with_a_record_waiting,
       (SELECT coalesce(sum(size), 0) FROM waiting) AS bytes_with_a_record_waiting,
       (SELECT count(*) FROM addr WHERE last < to_char(now() AT TIME ZONE 'utc'
          - interval '30 days', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')) AS addresses_last_removed_over_30_days_ago,
       (SELECT doc::jsonb ->> 'first_run' FROM deleted_blobs WHERE sha256 = repeat('0', 64)) AS first_run;
ROLLBACK;
