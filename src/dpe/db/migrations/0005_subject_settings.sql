CREATE TABLE subject_settings(
    subject_id TEXT PRIMARY KEY REFERENCES subjects(id),
    response_mode TEXT NOT NULL DEFAULT 'third_person' CHECK(response_mode IN ('first_person','third_person')),
    disclosure_text TEXT,
    banned_phrases_json TEXT NOT NULL DEFAULT '[]',
    advice_note TEXT,
    corpus_end_override TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO subject_settings(subject_id) SELECT id FROM subjects;
CREATE TRIGGER initialize_subject_settings AFTER INSERT ON subjects BEGIN
    INSERT INTO subject_settings(subject_id) VALUES(new.id);
END;
ALTER TABLE subject_settings ADD COLUMN query_expansions_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE evaluation_cases ADD COLUMN expected_class TEXT;
