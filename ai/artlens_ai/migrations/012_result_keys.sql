-- Keys for sending test results to the public dashboard (#434), POST /v1/results. A table of their own,
-- so a scan, upload or team key can never send results, and a results key can never do anything else.
-- Only a SHA-256 hash is stored; the key is shown once, when it is made (artlens_ai.api_keys results).
CREATE TABLE result_keys (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label text NOT NULL CHECK (length(label) BETWEEN 1 AND 100),
    key_hash text NOT NULL UNIQUE CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);
