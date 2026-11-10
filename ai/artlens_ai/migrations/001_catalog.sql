CREATE TABLE artists (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    birth_year int,
    death_year int,
    nationality text,
    bio text,
    wikidata_url text,
    UNIQUE NULLS NOT DISTINCT (name, birth_year, death_year)
);

CREATE TABLE artworks (
    id text PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('met', 'aic')),
    source_id text NOT NULL,
    title text NOT NULL,
    artist_id bigint REFERENCES artists (id),
    date_display text,
    medium text,
    dimensions text,
    classification text,
    description text,
    description_licence text,
    credit_line text,
    source_url text NOT NULL,
    image_url text NOT NULL,
    image_path text,
    -- Only works the museum has released as CC0 may be stored.
    licence text NOT NULL CHECK (licence = 'CC0'),
    ingested_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, source_id)
);
