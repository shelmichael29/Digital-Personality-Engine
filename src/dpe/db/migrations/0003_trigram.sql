ALTER TABLE documents ADD COLUMN minhash3 TEXT;
ALTER TABLE documents ADD COLUMN shingles3 INTEGER;
ALTER TABLE holdouts ADD COLUMN minhash3 TEXT;
ALTER TABLE holdouts ADD COLUMN shingles3 INTEGER;
CREATE TABLE possible_duplicates(doc_a INTEGER NOT NULL REFERENCES documents, doc_b INTEGER NOT NULL REFERENCES documents,
    jaccard3 REAL NOT NULL, containment REAL NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK(doc_a < doc_b), PRIMARY KEY(doc_a,doc_b));
