-- Galleries in India and their events, which usually run over a weekend (Friday to Sunday).
CREATE TABLE galleries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE,
    city text NOT NULL,
    latitude double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180)
);

CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gallery_id bigint NOT NULL REFERENCES galleries (id) ON DELETE CASCADE,
    name text NOT NULL,
    description text,
    starts_on date NOT NULL,
    ends_on date NOT NULL,
    CHECK (ends_on >= starts_on)
);
CREATE INDEX events_gallery_idx ON events (gallery_id, starts_on);

-- Sample data until real galleries join: the names are placeholders, the cities are real.
INSERT INTO galleries (name, city, latitude, longitude) VALUES
    ('Gallery ABC', 'Chennai', 13.0827, 80.2707),
    ('Gallery EFG', 'Mumbai', 19.0760, 72.8777),
    ('Gallery HIJ', 'New Delhi', 28.6139, 77.2090),
    ('Gallery KLM', 'Bengaluru', 12.9716, 77.5946),
    ('Gallery NOP', 'Kolkata', 22.5726, 88.3639),
    ('Gallery QRS', 'Jaipur', 26.9124, 75.7873),
    ('Gallery TUV', 'Kochi', 9.9312, 76.2673),
    ('Gallery WXY', 'Hyderabad', 17.3850, 78.4867),
    ('Gallery Z', 'Guwahati', 26.1445, 91.7362);

INSERT INTO events (gallery_id, name, description, starts_on, ends_on)
SELECT g.id, e.name, e.description, e.starts_on::date, e.ends_on::date
FROM (VALUES
    ('Gallery ABC', 'Monsoon Colours', 'Watercolours of the Coromandel coast.', '2026-11-06', '2026-11-08'),
    ('Gallery ABC', 'Temple Lines', 'Ink drawings of South Indian temples.', '2026-11-13', '2026-11-15'),
    ('Gallery ABC', 'Kolam and Form', 'Floor patterns turned into prints.', '2026-11-20', '2026-11-22'),
    ('Gallery EFG', 'City of Seven Islands', 'Paintings of old Bombay.', '2026-11-27', '2026-11-29'),
    ('Gallery HIJ', 'Winter Miniatures', 'Contemporary miniature painting.', '2026-12-04', '2026-12-06'),
    ('Gallery KLM', 'Garden City Portraits', 'Portraits by Bengaluru artists.', '2026-10-30', '2026-11-01'),
    ('Gallery TUV', 'Backwater Light', 'Oil paintings of Kerala''s backwaters.', '2026-11-13', '2026-11-15')
) AS e (gallery, name, description, starts_on, ends_on)
JOIN galleries g ON g.name = e.gallery;
