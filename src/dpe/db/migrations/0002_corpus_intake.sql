ALTER TABLE sources ADD COLUMN recording_date TEXT;
ALTER TABLE sources ADD COLUMN date_basis TEXT NOT NULL DEFAULT 'unknown' CHECK(date_basis IN ('recorded','published','aired','uploaded','unknown'));
ALTER TABLE sources ADD COLUMN speaker_basis TEXT CHECK(speaker_basis IN ('labeled','single_speaker_verified','unlabeled'));
ALTER TABLE sources ADD COLUMN authored_by_subject INTEGER NOT NULL DEFAULT 0 CHECK(authored_by_subject IN (0,1));
ALTER TABLE sources ADD COLUMN canonical_url TEXT;
ALTER TABLE documents ADD COLUMN minhash TEXT;
ALTER TABLE documents ADD COLUMN duplicate_of INTEGER REFERENCES documents;
ALTER TABLE documents ADD COLUMN raw_sha256 TEXT;
CREATE TABLE source_urls(id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects, source_id INTEGER NOT NULL REFERENCES sources, url TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('canonical','alt')), UNIQUE(subject_id,url));
CREATE TABLE source_metadata(source_id INTEGER PRIMARY KEY REFERENCES sources, duration_min REAL, word_count INTEGER, asr_tool TEXT, obtained_on TEXT, obtained_from TEXT, rights_terms_seen TEXT, completeness TEXT CHECK(completeness IN ('full','partial')), catalog_row_json TEXT);
CREATE TABLE holdouts(id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects, source_key TEXT NOT NULL, sha256 TEXT, url TEXT, minhash TEXT, date_value TEXT, reserved_by TEXT, reserved_on TEXT NOT NULL, reason TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(subject_id,source_key));
CREATE TABLE rights_events(id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources, old_status TEXT, new_status TEXT NOT NULL, old_redistributable INTEGER, new_redistributable INTEGER NOT NULL, note TEXT, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, origin TEXT NOT NULL CHECK(origin IN ('manifest','rights_file','cli')));
CREATE TABLE tags(id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects, name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 40 AND name NOT GLOB '*[^a-z0-9-]*'), UNIQUE(subject_id,name));
CREATE TABLE source_tags(source_id INTEGER NOT NULL REFERENCES sources, tag_id INTEGER NOT NULL REFERENCES tags, origin TEXT NOT NULL CHECK(origin IN ('catalog','manifest','cli')), PRIMARY KEY(source_id,tag_id));
CREATE UNIQUE INDEX segments_document_identity ON segments(id,document_id);
CREATE TABLE exchanges(id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources, document_id INTEGER NOT NULL, ordinal INTEGER NOT NULL, start_ms INTEGER, end_ms INTEGER, prompt_text TEXT NOT NULL, answer_text TEXT NOT NULL,
    prompt_first_segment INTEGER NOT NULL, prompt_last_segment INTEGER NOT NULL, answer_first_segment INTEGER NOT NULL, answer_last_segment INTEGER NOT NULL,
    UNIQUE(document_id,ordinal), FOREIGN KEY(document_id,source_id) REFERENCES documents(id,source_id),
    FOREIGN KEY(prompt_first_segment,document_id) REFERENCES segments(id,document_id),
    FOREIGN KEY(prompt_last_segment,document_id) REFERENCES segments(id,document_id),
    FOREIGN KEY(answer_first_segment,document_id) REFERENCES segments(id,document_id),
    FOREIGN KEY(answer_last_segment,document_id) REFERENCES segments(id,document_id));
CREATE TABLE exchange_tags(exchange_id INTEGER NOT NULL REFERENCES exchanges, tag_id INTEGER NOT NULL REFERENCES tags, origin TEXT NOT NULL CHECK(origin IN ('catalog','manifest','cli')), PRIMARY KEY(exchange_id,tag_id));
CREATE VIRTUAL TABLE exchanges_fts USING fts5(prompt_text,answer_text,content='exchanges',tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER exchanges_insert AFTER INSERT ON exchanges BEGIN
    INSERT INTO exchanges_fts(rowid,prompt_text,answer_text) VALUES(new.id,new.prompt_text,new.answer_text);
END;
CREATE TRIGGER exchanges_delete AFTER DELETE ON exchanges BEGIN
    INSERT INTO exchanges_fts(exchanges_fts,rowid,prompt_text,answer_text) VALUES('delete',old.id,old.prompt_text,old.answer_text);
END;
CREATE TRIGGER exchanges_update AFTER UPDATE ON exchanges BEGIN
    INSERT INTO exchanges_fts(exchanges_fts,rowid,prompt_text,answer_text) VALUES('delete',old.id,old.prompt_text,old.answer_text);
    INSERT INTO exchanges_fts(rowid,prompt_text,answer_text) VALUES(new.id,new.prompt_text,new.answer_text);
END;
UPDATE sources SET authored_by_subject=1 WHERE source_type IN ('book','book_excerpt','article','biography','research_paper') AND EXISTS(SELECT 1 FROM documents WHERE source_id=sources.id AND media_format<>'transcript');
UPDATE sources SET speaker_basis='labeled' WHERE EXISTS(SELECT 1 FROM documents WHERE source_id=sources.id AND media_format='transcript');
UPDATE sources SET canonical_url=dpe_legacy_url(url) WHERE url IS NOT NULL AND trim(url)<>'';
INSERT INTO source_urls(subject_id,source_id,url,kind) SELECT subject_id,min(id),canonical_url,'canonical' FROM sources WHERE canonical_url IS NOT NULL GROUP BY subject_id,canonical_url;
CREATE TABLE new_principles(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    principle_key TEXT NOT NULL,
    topic TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('documented', 'publisher_summary', 'description_only', 'research_abstract', 'inference')),
    caveat TEXT,
    review_state TEXT NOT NULL CHECK(review_state IN ('unreviewed', 'reviewed', 'disputed')) DEFAULT 'unreviewed',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), UNIQUE(subject_id,principle_key));

INSERT INTO new_principles SELECT * FROM principles;
DROP TRIGGER evidence_subject_insert;
DROP TRIGGER evidence_subject_update;
DROP TABLE principles;
ALTER TABLE new_principles RENAME TO principles;
CREATE TRIGGER principles_insert AFTER INSERT ON principles BEGIN
INSERT INTO principles_fts(rowid, topic, summary, caveat) VALUES(new.id, new.topic, new.summary, new.caveat);
END;
CREATE TRIGGER principles_delete AFTER DELETE ON principles BEGIN
INSERT INTO principles_fts(principles_fts, rowid, topic, summary, caveat) VALUES('delete', old.id, old.topic, old.summary, old.caveat);
END;
CREATE TRIGGER principles_update AFTER UPDATE ON principles BEGIN
INSERT INTO principles_fts(principles_fts, rowid, topic, summary, caveat) VALUES('delete', old.id, old.topic, old.summary, old.caveat);
INSERT INTO principles_fts(rowid, topic, summary, caveat) VALUES(new.id, new.topic, new.summary, new.caveat);
END;


CREATE TRIGGER evidence_subject_insert BEFORE INSERT ON principle_evidence WHEN (SELECT subject_id FROM principles WHERE id=new.principle_id) <> (SELECT subject_id FROM sources WHERE id=new.source_id) BEGIN SELECT RAISE(ABORT,'principle_evidence: subject mismatch'); END;
CREATE TRIGGER evidence_subject_update BEFORE UPDATE ON principle_evidence WHEN (SELECT subject_id FROM principles WHERE id=new.principle_id) <> (SELECT subject_id FROM sources WHERE id=new.source_id) BEGIN SELECT RAISE(ABORT,'principle_evidence: subject mismatch'); END;

INSERT INTO principles_fts(principles_fts) VALUES('rebuild');
INSERT INTO principles_fts(principles_fts,rank) VALUES('integrity-check',1);
ALTER TABLE principle_evidence ADD COLUMN excerpt TEXT CHECK(length(excerpt)<=300);

ALTER TABLE principles ADD COLUMN review_note TEXT;

CREATE TRIGGER sources_reject_new_holdout BEFORE INSERT ON sources WHEN new.is_holdout=1 BEGIN
    SELECT RAISE(ABORT,'holdouts are never imported; reserve them with dpe holdout reserve');
END;
