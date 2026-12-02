CREATE TABLE assessment_print_runs (
    id UUID PRIMARY KEY,
    assessment_id UUID NOT NULL REFERENCES assessment_sets(id) ON DELETE CASCADE,
    request_key UUID NOT NULL,
    source_revision BIGINT NOT NULL,
    snapshot JSONB NOT NULL,
    student_codes TEXT[] NOT NULL,
    main_pdf BYTEA NOT NULL,
    spare_pdf BYTEA,
    initial_spares INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (assessment_id, request_key)
);

CREATE TABLE assessment_paper_pages (
    id UUID PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES assessment_print_runs(id) ON DELETE CASCADE,
    short_code TEXT NOT NULL,
    copy_number INTEGER,
    variant_number INTEGER,
    page_number INTEGER NOT NULL,
    task_numbers INTEGER[] NOT NULL,
    UNIQUE (run_id, short_code),
    UNIQUE (run_id, id)
);

CREATE TABLE assessment_paper_scans (
    id UUID PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES assessment_print_runs(id) ON DELETE CASCADE,
    page_id UUID,
    digest TEXT NOT NULL,
    jpeg BYTEA NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','processing','matched','needs_review')),
    reason TEXT,
    student_code TEXT,
    task_number INTEGER,
    continuation_number INTEGER,
    claimed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, digest),
    UNIQUE (page_id),
    FOREIGN KEY (run_id, page_id) REFERENCES assessment_paper_pages(run_id, id)
);
CREATE INDEX assessment_paper_scans_queue ON assessment_paper_scans (created_at)
    WHERE status IN ('queued', 'processing');

CREATE TABLE assessment_paper_spare_batches (
    run_id UUID NOT NULL REFERENCES assessment_print_runs(id) ON DELETE CASCADE,
    request_key UUID NOT NULL,
    count INTEGER NOT NULL,
    pdf BYTEA NOT NULL,
    PRIMARY KEY (run_id, request_key)
);

CREATE TABLE assessment_paper_reviews (
    id UUID PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES assessment_print_runs(id) ON DELETE CASCADE,
    page_id UUID NOT NULL REFERENCES assessment_paper_pages(id) ON DELETE CASCADE,
    signature TEXT NOT NULL,
    scan_ids UUID[] NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued','processing','ready','failed')),
    reason TEXT,
    report JSONB,
    cost_rub NUMERIC,
    claimed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, page_id, signature)
);
CREATE INDEX assessment_paper_reviews_queue ON assessment_paper_reviews (created_at)
    WHERE status IN ('queued', 'processing');
