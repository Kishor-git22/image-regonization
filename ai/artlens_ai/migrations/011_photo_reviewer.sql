-- Photos visitors choose to send (#494) are seen by the owner only, so a team key alone is not
-- enough: it must also be marked, when it is made, as one that may review photos.
ALTER TABLE team_keys ADD COLUMN reviews_photos boolean NOT NULL DEFAULT false;
