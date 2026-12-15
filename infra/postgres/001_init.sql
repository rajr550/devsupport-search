CREATE TABLE IF NOT EXISTS posts (
    site TEXT NOT NULL,
    post_id BIGINT NOT NULL,
    post_type SMALLINT NOT NULL,
    parent_id BIGINT,
    accepted_answer_id BIGINT,
    title TEXT,
    body_html TEXT NOT NULL,
    tags TEXT[],
    score INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL,
    edited_at TIMESTAMPTZ,
    version INT NOT NULL DEFAULT 1,
    deleted_at TIMESTAMPTZ,
    PRIMARY KEY (site, post_id)
);
CREATE INDEX IF NOT EXISTS posts_site_created ON posts (site, created_at);
CREATE INDEX IF NOT EXISTS posts_parent ON posts (site, parent_id);

CREATE TABLE IF NOT EXISTS post_links (
    site TEXT NOT NULL,
    post_id BIGINT NOT NULL,
    related_post_id BIGINT NOT NULL,
    link_type SMALLINT NOT NULL,
    PRIMARY KEY (site, post_id, related_post_id, link_type)
);

CREATE TABLE IF NOT EXISTS chunks (
    label BIGSERIAL PRIMARY KEY,
    chunk_id TEXT NOT NULL UNIQUE,
    site TEXT NOT NULL,
    post_id BIGINT NOT NULL,
    version INT NOT NULL,
    chunk_idx INT NOT NULL,
    text TEXT NOT NULL,
    content_hash BYTEA NOT NULL,
    dup_cluster_id BIGINT,
    token_count INT NOT NULL,
    embed_model TEXT NOT NULL,
    index_version INT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    FOREIGN KEY (site, post_id) REFERENCES posts (site, post_id)
);
CREATE INDEX IF NOT EXISTS chunks_post ON chunks (site, post_id);
CREATE INDEX IF NOT EXISTS chunks_status ON chunks (status);

CREATE TABLE IF NOT EXISTS api_keys (
    key_id TEXT PRIMARY KEY,
    key_hash BYTEA NOT NULL,
    name TEXT NOT NULL,
    rate_limit_per_min INT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS query_log (
    query_id UUID PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    api_key_id TEXT NOT NULL REFERENCES api_keys (key_id),
    endpoint TEXT NOT NULL,
    query_text TEXT NOT NULL,
    latency_ms INT NOT NULL,
    stage_timings JSONB,
    result_labels BIGINT[],
    cache_hit BOOLEAN NOT NULL,
    degraded TEXT,
    index_version INT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id BIGSERIAL PRIMARY KEY,
    query_id UUID NOT NULL REFERENCES query_log (query_id),
    rating SMALLINT NOT NULL,
    site TEXT,
    post_id BIGINT,
    comment TEXT,
    ts TIMESTAMPTZ NOT NULL DEFAULT now()
);
