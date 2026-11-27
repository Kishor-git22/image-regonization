-- A key may belong to one gallery: only such a key can upload artworks, and only to that
-- gallery's events. Keys without a gallery (every install's own key) can scan but never upload.
ALTER TABLE api_keys ADD COLUMN gallery_id bigint REFERENCES galleries (id) ON DELETE CASCADE;
CREATE INDEX api_keys_gallery_idx ON api_keys (gallery_id) WHERE gallery_id IS NOT NULL;
