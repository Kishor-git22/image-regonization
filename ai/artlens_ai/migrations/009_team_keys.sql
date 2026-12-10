-- Team keys (#304): one per team member, for the read-only /v1/team/* endpoints. A table of
-- their own, so an install or gallery key can never pass a team check. Only a SHA-256 hash of
-- each key is stored; the key is shown once, when it is created (artlens_ai.api_keys team).
CREATE TABLE team_keys (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label text NOT NULL CHECK (length(label) BETWEEN 1 AND 100),
    key_hash text NOT NULL UNIQUE CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);
