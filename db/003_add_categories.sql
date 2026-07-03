-- Paper categories: a managed category table + a nullable FK on read_status.
-- Idempotent: IF NOT EXISTS / ON CONFLICT DO NOTHING.
CREATE TABLE IF NOT EXISTS category (
    id SERIAL PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);

ALTER TABLE read_status ADD COLUMN IF NOT EXISTS category_id INTEGER REFERENCES category(id);

INSERT INTO category (name, sort_order) VALUES
    ('agent', 1),
    ('llm', 2),
    ('语音', 3),
    ('具身智能', 4),
    ('其他', 5)
ON CONFLICT (name) DO NOTHING;

-- One-time backfill of the existing data/paper/* files into the categories above.
WITH mapping(key, cname) AS (VALUES
    ('/paper/a-mem-agentic-memory-for-llm-agents.html', 'agent'),
    ('/paper/agentic-proving-for-program-verification.html', 'agent'),
    ('/paper/agentic-retrieval-augmented-generation-survey.html', 'agent'),
    ('/paper/co-react-rubrics-as-step-level-collaborators.html', 'agent'),
    ('/paper/dart-semantic-recoverability-for-structured-tool-agents.html', 'agent'),
    ('/paper/eve-agent-evidence-verifiable-self-evolving-agents.html', 'agent'),
    ('/paper/from-raw-experience-to-skill-consumption.html', 'agent'),
    ('/paper/magma-multi-graph-agentic-memory-architecture.html', 'agent'),
    ('/paper/memory-in-the-age-of-ai-agents.html', 'agent'),
    ('/paper/rma-research-math-agents.html', 'agent'),
    ('/paper/skillopt-executive-strategy-for-self-evolving-agent-skills.html', 'agent'),
    ('/paper/sok-agentic-rag.html', 'agent'),
    ('/paper/vikingmem.html', 'agent'),
    ('/paper/voyager.html', 'agent'),
    ('/paper/generative-agents.html', 'agent'),
    ('/paper/llm-agents-for-recommender-systems-survey.html', 'agent'),
    ('/paper/react-paper/', 'agent'),
    ('/paper/parallel-context-compaction.html', 'agent'),
    ('/paper/agent-harness-engineering-survey.html', 'agent'),
    ('/paper/claude-code-index.html', 'agent'),
    ('/paper/claude-code-multi-agent-orchestration.html', 'agent'),
    ('/paper/claude-code-part1.html', 'agent'),
    ('/paper/claude-code-part2.html', 'agent'),
    ('/paper/claude-code-part3.html', 'agent'),
    ('/paper/claude-code.html', 'agent'),
    ('/paper/dive-into-claude-code.html', 'agent'),
    ('/paper/is-grep-all-you-need-how-agent-harnesses-reshape-agentic-search.html', 'agent'),
    ('/paper/scaling-laws-for-neural-language-models.html', 'llm'),
    ('/paper/training-compute-optimal-large-language-models.html', 'llm'),
    ('/paper/LoRA-Without-Regret.html', 'llm'),
    ('/paper/test-time-training.html', 'llm'),
    ('/paper/test-time-training-long-context.html', 'llm'),
    ('/paper/in-place-test-time-training.html', 'llm'),
    ('/paper/learning-to-discover-at-test-time.html', 'llm'),
    ('/paper/latent-rag-reasoning-in-latent-space.html', 'llm'),
    ('/paper/qwen3-technical-report.html', 'llm'),
    ('/paper/deepseek-v4/', 'llm'),
    ('/paper/deepseek-ocr.html', 'llm'),
    ('/paper/QwenPaw.html', 'llm'),
    ('/paper/attention-is-all-you-need/', 'llm'),
    ('/paper/universal-transferable-adversarial-attacks.html', 'llm'),
    ('/paper/cosyvoice-1.html', '语音'),
    ('/paper/cosyvoice-2.html', '语音'),
    ('/paper/cosyvoice-3.html', '语音'),
    ('/paper/cot-training-for-e2e-spoken-dialogue.html', '语音'),
    ('/paper/fish-audio-s2.html', '语音'),
    ('/paper/fish-speech.html', '语音'),
    ('/paper/from-turn-taking-to-synchronous-dialogue.html', '语音'),
    ('/paper/recent-advances-in-speech-language-models-a-survey.html', '语音'),
    ('/paper/semantic-aware-interruption-detection.html', '语音'),
    ('/paper/spoken-language-models-survey.html', '语音'),
    ('/paper/survey-of-turn-taking-modeling-in-spoken-dialogue-systems.html', '语音'),
    ('/paper/timing-sensitive-turn-taking-in-spoken-dialogue-systems.html', '语音'),
    ('/paper/wavchat-spoken-dialogue-models-survey.html', '语音'),
    ('/paper/llm-multi-turn-dialogue-systems-survey.html', '语音'),
    ('/paper/atde-embodied.html', '具身智能'),
    ('/paper/cambridge-world-model.html', '具身智能'),
    ('/paper/dreamerv3.html', '具身智能'),
    ('/paper/embodied-ai-roadmap.html', '具身智能'),
    ('/paper/embodied-ai-survey-2025.html', '具身智能'),
    ('/paper/embodied-ai-survey-simulators.html', '具身智能'),
    ('/paper/palm-e.html', '具身智能'),
    ('/paper/rt-1.html', '具身智能'),
    ('/paper/rt-2.html', '具身智能'),
    ('/paper/world-models.html', '具身智能'),
    ('/paper/paper-2209-07753.html', '具身智能'),
    ('/paper/fast-rcnn/', '其他'),
    ('/paper/vision-transformer-vit.html', '其他'),
    ('/paper/kronos-foundation-model-financial-markets.html', '其他'),
    ('/paper/how-to-classify-customer-support-topics-with-hugo-ai.html', '其他'),
    ('/paper/infra-bayesian-rl-worst-case-robustness.html', '其他'),
    ('/paper/Bobillo-2026-UV-Protection-Habits-IMID.html', '其他'),
    ('/paper/Siddiqee-2023-Sun-Exposure-Vitamin-D-Knowledge.html', '其他')
)
UPDATE read_status r
SET category_id = c.id
FROM mapping m
JOIN category c ON c.name = m.cname
WHERE r.key = m.key;
