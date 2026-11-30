# SQLite schema, versions 1 and 2

Milestone 4 adds no migration. The database schema was at version 5 in Milestone 4. Evaluation artifacts live under the private evaluation root.

Milestone 5 adds migration `0006_family_vault.sql`. It creates a public vault for an existing database, labels existing subjects public figures, adds the family access and consent tables, and stores media assets, wearable regions, quarantine, and the deletion chain. It rebuilds sources and import audit runs to extend their existing enum constraints while retaining the previous rows and indexes. The user version is 6.


Each CREATE TABLE below specifies every column, type, allowed enum value, default, key and reference. Timestamps are UTC ISO-8601. Document byte_size is the original byte count. sha256 identifies normalized UTF-8 for documents and original bytes for seed assets. Character offsets use a half-open interval. Timestamps within turns use milliseconds. Page bounds are inclusive. Duplicate references point to the first matching segment in the same subject. Natural keys resolve within their subject. Evidence connections require matching subjects. Both external-content FTS indexes maintain rowid alignment through triggers.

Schema changes append a numbered migration. The migrator records applied versions alongside PRAGMA user_version in one transaction. Newer versions are refused.

```sql
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE subjects(id TEXT PRIMARY KEY NOT NULL,
    display_name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE subject_assets(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    kind TEXT NOT NULL CHECK(kind IN ('profile', 'reasoning_framework', 'system_prompt', 'evaluation_protocol', 'collection_plan', 'other')),
    version TEXT NOT NULL,
    filename TEXT NOT NULL,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL, UNIQUE(subject_id,kind,version));
CREATE TABLE sources(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    source_key TEXT NOT NULL,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('book', 'book_excerpt', 'article', 'interview_transcript', 'lecture', 'podcast_episode', 'podcast_feed', 'video', 'publisher_description', 'publisher_announcement', 'research_paper', 'biography', 'other')),
    url TEXT,
    publisher TEXT,
    edition TEXT,
    identifiers_json TEXT,
    date_raw TEXT,
    date_value TEXT,
    date_precision TEXT NOT NULL CHECK(date_precision IN ('day', 'month', 'year', 'unknown', 'ongoing')),
    coverage TEXT NOT NULL CHECK(coverage IN ('full_text', 'reviewed_excerpt', 'abstract_only', 'description_only', 'metadata_only', 'catalog_only')),
    coverage_note TEXT,
    locator_note TEXT,
    rights_status TEXT NOT NULL CHECK(rights_status IN ('owned_licensed', 'permission_granted', 'public_domain', 'open_license', 'personal_research_copy', 'metadata_only', 'unknown')),
    rights_note TEXT NOT NULL,
    redistributable INTEGER NOT NULL DEFAULT 0 CHECK(redistributable IN (0,1)),
    acquisition_method TEXT NOT NULL CHECK(acquisition_method IN ('seed_migration', 'local_import', 'manual_entry')),
    is_holdout INTEGER NOT NULL DEFAULT 0 CHECK(is_holdout IN (0,1)),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), UNIQUE(subject_id,source_key));
CREATE TABLE import_runs(id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('seed', 'local_import')),
    input_name TEXT NOT NULL,
    input_sha256 TEXT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('success', 'failed', 'unchanged')),
    counts_json TEXT,
    message TEXT);
CREATE TABLE documents(id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    original_filename TEXT NOT NULL,
    media_format TEXT NOT NULL CHECK(media_format IN ('text', 'markdown', 'transcript')),
    language TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    transcript_method TEXT NOT NULL CHECK(transcript_method IN ('human', 'publisher', 'asr', 'unknown', 'not_applicable')),
    imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    import_run_id INTEGER NOT NULL REFERENCES import_runs, UNIQUE(source_id,sha256), UNIQUE(id,source_id));
CREATE TABLE speakers(id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    label TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('subject', 'host', 'guest', 'narrator', 'audience', 'unknown')),
    is_subject INTEGER NOT NULL DEFAULT 0 CHECK(is_subject IN (0,1)), CHECK(is_subject=(role='subject')), UNIQUE(source_id,label), UNIQUE(id,source_id));
CREATE TABLE segments(id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents,
    source_id INTEGER NOT NULL REFERENCES sources,
    ordinal INTEGER NOT NULL,
    speaker_id INTEGER REFERENCES speakers,
    text TEXT NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    start_ms INTEGER,
    end_ms INTEGER,
    page_start INTEGER,
    page_end INTEGER,
    section TEXT,
    locator TEXT NOT NULL,
    attribution_confidence TEXT NOT NULL CHECK(attribution_confidence IN ('verified', 'high', 'low', 'unknown', 'not_applicable')),
    content_hash TEXT NOT NULL,
    duplicate_of INTEGER REFERENCES segments,
    word_count INTEGER NOT NULL, UNIQUE(document_id,ordinal), FOREIGN KEY(document_id,source_id) REFERENCES documents(id,source_id), FOREIGN KEY(speaker_id,source_id) REFERENCES speakers(id,source_id), UNIQUE(id,source_id));
CREATE INDEX segments_hash ON segments(content_hash,id);
CREATE TABLE principles(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    principle_key TEXT NOT NULL,
    topic TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('documented', 'publisher_summary', 'description_only', 'research_abstract', 'inference')),
    caveat TEXT,
    review_state TEXT NOT NULL CHECK(review_state IN ('unreviewed', 'reviewed')) DEFAULT 'unreviewed',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), UNIQUE(subject_id,principle_key));
CREATE TABLE principle_evidence(id INTEGER PRIMARY KEY,
    principle_id INTEGER NOT NULL REFERENCES principles,
    source_id INTEGER NOT NULL REFERENCES sources,
    segment_id INTEGER REFERENCES segments,
    locator TEXT,
    relation TEXT NOT NULL CHECK(relation IN ('supports', 'qualifies', 'contradicts')) DEFAULT 'supports',
    note TEXT, FOREIGN KEY(segment_id,source_id) REFERENCES segments(id,source_id));
CREATE UNIQUE INDEX evidence_unique ON principle_evidence(principle_id,source_id,IFNULL(segment_id,0));
CREATE TABLE evaluation_cases(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    case_key TEXT NOT NULL,
    question TEXT NOT NULL,
    expected_behavior TEXT NOT NULL,
    case_kind TEXT NOT NULL CHECK(case_kind IN ('smoke', 'holdout')) DEFAULT 'smoke',
    origin TEXT NOT NULL, UNIQUE(subject_id,case_key));
CREATE TABLE evaluation_case_principles(case_id INTEGER NOT NULL REFERENCES evaluation_cases,
    principle_id INTEGER NOT NULL REFERENCES principles, PRIMARY KEY(case_id,principle_id));
CREATE VIRTUAL TABLE principles_fts USING fts5(topic, summary, caveat, content='principles', tokenize='porter unicode61 remove_diacritics 2');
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

CREATE VIRTUAL TABLE segments_fts USING fts5(text, section, content='segments', tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER segments_insert AFTER INSERT ON segments BEGIN
INSERT INTO segments_fts(rowid, text, section) VALUES(new.id, new.text, new.section);
END;
CREATE TRIGGER segments_delete AFTER DELETE ON segments BEGIN
INSERT INTO segments_fts(segments_fts, rowid, text, section) VALUES('delete', old.id, old.text, old.section);
END;
CREATE TRIGGER segments_update AFTER UPDATE ON segments BEGIN
INSERT INTO segments_fts(segments_fts, rowid, text, section) VALUES('delete', old.id, old.text, old.section);
INSERT INTO segments_fts(rowid, text, section) VALUES(new.id, new.text, new.section);
END;
CREATE TRIGGER evidence_subject_insert BEFORE INSERT ON principle_evidence WHEN (SELECT subject_id FROM principles WHERE id=new.principle_id) <> (SELECT subject_id FROM sources WHERE id=new.source_id) BEGIN SELECT RAISE(ABORT,'principle_evidence: subject mismatch'); END;
CREATE TRIGGER evidence_subject_update BEFORE UPDATE ON principle_evidence WHEN (SELECT subject_id FROM principles WHERE id=new.principle_id) <> (SELECT subject_id FROM sources WHERE id=new.source_id) BEGIN SELECT RAISE(ABORT,'principle_evidence: subject mismatch'); END;

```

## Schema version 2

The complete [0002 migration](../src/dpe/db/migrations/0002_corpus_intake.sql) defines the new columns, constraints, backfills, and triggers. The migrator checks foreign keys before committing the principles rebuild.

| Tables | Stored information |
|---|---|
| sources, source_urls, source_metadata | Date and speaker basis, authorship, canonical and alternate URLs, catalog measurements and original metadata. |
| documents | Raw and normalized hashes, 128-value MinHash, preferred document reference. |
| holdouts | Subject-scoped keys, optional identity signals and reservation metadata. |
| rights_events | Old and new rights, redistribution flags, note, date and origin. |
| exchanges, exchanges_fts | Document-bound prompt/answer segment ranges and separately indexed text columns. |
| tags, source_tags, exchange_tags | Subject-scoped slugs and assignments with origin. |
| principles, principle_evidence | Disputed review state and optional verbatim excerpt up to 300 characters. |


### Migration 0003

Documents and holdouts gain minhash3 and shingles3. The migration fingerprints existing documents from segments in ordinal order, inside the migration transaction. Existing holdouts can acquire trigram signals by reserving again with the original private files. The possible_duplicates table stores ordered document IDs, estimated trigram Jaccard, the larger directional containment, and creation time.

### Migration 0004

`passage_anchor_counts` records the number of documents containing each anchor per subject. The migration enriches legacy document signatures from segments in ordinal order and initializes the counts. Import increments each distinct anchor once per document inside its transaction. Reserving holdouts refreshes the subject’s counts. Search reads persisted signatures.

### Migration 0005

subject_settings has one row per subject. Migration back-fills existing subjects and an insert trigger initializes new subjects. response_mode defaults to third_person. Optional disclosure_text, advice_note and corpus_end_override customize conversation behavior. banned_phrases_json defaults to an empty list. updated_at records settings changes. Generated instruction versions are stored in subject_assets with a content digest.

The query_expansions_json column defaults to an empty JSON object. Subject descriptors map case-insensitive question terms to lists of retrieval terms in query_expansions. Configuring or importing a subject applies its map. The nullable evaluation_cases.expected_class records an explicit routing expectation. A descriptor can set expected_classes by case key on initial or repeated seed import without modifying the versioned seed assets.

## Schema 7

Migration `0007_transcription.sql` adds `vault.external_asr_allowed` (null allows none), `transcription_runs` and `segment_words`. Transcription provenance cascades with source deletion. Word rows cascade with their segment. Word times are nullable recording-timeline positions. Deletion intents also identify transcription rows and private staged packages so ledger replay and integrity checks cover them. No ASR content is added to FTS.
