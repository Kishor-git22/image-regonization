-- A record that shows only a part of another work, such as one screen of a pair. part_of holds the
-- whole's duplicate_group, or its id when it has none. Two parts of one whole are not linked to each other.
ALTER TABLE artworks ADD COLUMN part_of text;
CREATE INDEX artworks_part_of_idx ON artworks (part_of) WHERE part_of IS NOT NULL;
