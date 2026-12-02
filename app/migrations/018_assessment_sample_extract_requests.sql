CREATE TABLE assessment_sample_extract_requests (
    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_key UUID NOT NULL,
    PRIMARY KEY (owner_id, request_key)
);
