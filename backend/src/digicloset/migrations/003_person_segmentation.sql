-- Segmentation results for a photo of the wearer.
--
-- One background-removal pass at upload produces all three: the cutout is the
-- canonical image when the user asked for the background gone, its alpha keeps
-- the try-on from repainting the background, and the bounding box aims the
-- render at the body. This is what replaced the hand-placed anchors.
ALTER TABLE person_photos ADD COLUMN cutout_path TEXT;
ALTER TABLE person_photos ADD COLUMN body_box_json TEXT;
ALTER TABLE person_photos ADD COLUMN background_removed INTEGER NOT NULL DEFAULT 0;
