ALTER TABLE assessment_requests ALTER COLUMN assessment_id DROP NOT NULL;
ALTER TABLE assessment_requests ADD CONSTRAINT assessment_requests_owner_fk
    FOREIGN KEY (owner_id) REFERENCES users (id) ON DELETE CASCADE;
