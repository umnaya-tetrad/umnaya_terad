CREATE TABLE assessment_sets (
    id UUID PRIMARY KEY,
    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0),
    plan JSONB NOT NULL CHECK (jsonb_typeof(plan) = 'object'),
    variants JSONB NOT NULL CHECK (jsonb_typeof(variants) = 'array'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_id, id)
);

CREATE INDEX assessment_sets_owner_updated_idx
    ON assessment_sets (owner_id, updated_at DESC, id DESC);

CREATE TABLE assessment_requests (
    owner_id UUID NOT NULL,
    request_key UUID NOT NULL,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    assessment_id UUID NOT NULL,
    PRIMARY KEY (owner_id, request_key),
    FOREIGN KEY (owner_id, assessment_id)
        REFERENCES assessment_sets (owner_id, id) ON DELETE CASCADE
);
