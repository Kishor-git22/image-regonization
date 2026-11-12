-- Records that show the same artwork share a group key: the smallest id in the group.
-- Museums sometimes hold the same image under two records, or two impressions of one print.
ALTER TABLE artworks ADD COLUMN duplicate_group text;
CREATE INDEX artworks_duplicate_group_idx ON artworks (duplicate_group) WHERE duplicate_group IS NOT NULL;
