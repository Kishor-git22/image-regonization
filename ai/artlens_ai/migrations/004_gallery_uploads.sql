-- Artworks uploaded to a gallery event from the app. They are not CC0, so each one records
-- when the uploader confirmed they own the rights.
ALTER TABLE artworks
    ADD COLUMN event_id bigint REFERENCES events (id),
    ADD COLUMN price text,
    ADD COLUMN rights_confirmed_at timestamptz,
    ALTER COLUMN source_url DROP NOT NULL,
    ALTER COLUMN image_url DROP NOT NULL,
    DROP CONSTRAINT artworks_source_check,
    DROP CONSTRAINT artworks_licence_check,
    ADD CONSTRAINT artworks_source_check CHECK (source IN ('met', 'aic', 'gallery')),
    ADD CONSTRAINT artworks_museum_links_check CHECK (
        source = 'gallery' OR (source_url IS NOT NULL AND image_url IS NOT NULL)
    ),
    ADD CONSTRAINT artworks_licence_check CHECK (
        (source <> 'gallery' AND licence = 'CC0')
        OR (source = 'gallery' AND licence = 'gallery' AND event_id IS NOT NULL AND rights_confirmed_at IS NOT NULL)
    );
CREATE INDEX artworks_event_idx ON artworks (event_id) WHERE event_id IS NOT NULL;
