-- Attribution data for CC BY-SA compliance. Display-only: never indexed or searched.
ALTER TABLE posts ADD COLUMN IF NOT EXISTS content_license TEXT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS owner_user_id BIGINT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS owner_display_name TEXT;
