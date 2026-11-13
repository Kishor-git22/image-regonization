-- What a visitor sees about an uploaded artwork, worked out when it is uploaded:
-- its main colours ([{"hex": "#aabbcc", "share": 0.4}, ...]) and a line drawing of it.
ALTER TABLE artworks
    ADD COLUMN palette jsonb CHECK (palette IS NULL OR jsonb_typeof(palette) = 'array'),
    ADD COLUMN skeleton_path text;
