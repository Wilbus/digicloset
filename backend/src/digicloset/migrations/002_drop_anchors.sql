-- Hand-placed body anchors are gone.
--
-- They existed to aim the deterministic on-body compositor, which has been
-- replaced by a generative try-on: those models do their own human parsing, so
-- the ten taps per photo bought nothing they do not work out themselves.
--
-- DROP COLUMN needs SQLite >= 3.35; the image ships 3.46.
ALTER TABLE person_photos DROP COLUMN anchors_json;
