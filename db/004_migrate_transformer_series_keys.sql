-- Transformer trilogy moved into a shared data/paper/transformer-series/
-- folder; rewrite the read_status keys to the new nested paths so existing
-- read/category state carries over. Idempotent: only matches the old keys,
-- which no longer exist after the first run.
UPDATE read_status SET key = '/paper/transformer-series/attention-is-all-you-need/'
WHERE key = '/paper/attention-is-all-you-need/';

UPDATE read_status SET key = '/paper/transformer-series/gpt-1-improving-language-understanding/'
WHERE key = '/paper/gpt-1-improving-language-understanding/';

UPDATE read_status SET key = '/paper/transformer-series/bert-deep-bidirectional-transformers/'
WHERE key = '/paper/bert-deep-bidirectional-transformers/';
