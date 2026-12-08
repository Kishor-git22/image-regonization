-- One live key per self-registered install (#272): a second sign-up while one is live is
-- refused, so revoking that key cuts the install off. Hand-made keys are not affected.
CREATE UNIQUE INDEX api_keys_one_live_install_key ON api_keys (label)
    WHERE revoked_at IS NULL AND label LIKE 'auto: %';
