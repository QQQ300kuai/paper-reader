-- Add "added time" column: stable sort key, set on first sight and never
-- changed by edits/moves/git checkout.
-- Idempotent: ADD COLUMN IF NOT EXISTS (PostgreSQL 9.6+)
ALTER TABLE read_status ADD COLUMN IF NOT EXISTS added_at TEXT;
