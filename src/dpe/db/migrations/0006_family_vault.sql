PRAGMA legacy_alter_table=ON;
CREATE TABLE new_sources(id INTEGER PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects,
    source_key TEXT NOT NULL,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('book', 'book_excerpt', 'article', 'interview_transcript', 'lecture', 'podcast_episode', 'podcast_feed', 'video', 'publisher_description', 'publisher_announcement', 'research_paper', 'biography', 'other', 'personal_recording')),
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
    rights_status TEXT NOT NULL CHECK(rights_status IN ('owned_licensed', 'permission_granted', 'public_domain', 'open_license', 'personal_research_copy', 'metadata_only', 'unknown', 'consented_personal')),
    rights_note TEXT NOT NULL,
    redistributable INTEGER NOT NULL DEFAULT 0 CHECK(redistributable IN (0,1)),
    acquisition_method TEXT NOT NULL CHECK(acquisition_method IN ('seed_migration', 'local_import', 'manual_entry')),
    is_holdout INTEGER NOT NULL DEFAULT 0 CHECK(is_holdout IN (0,1)),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), recording_date TEXT, date_basis TEXT NOT NULL DEFAULT 'unknown' CHECK(date_basis IN ('recorded','published','aired','uploaded','unknown')), speaker_basis TEXT CHECK(speaker_basis IN ('labeled','single_speaker_verified','unlabeled')), authored_by_subject INTEGER NOT NULL DEFAULT 0 CHECK(authored_by_subject IN (0,1)), canonical_url TEXT, UNIQUE(subject_id,source_key));
INSERT INTO new_sources SELECT * FROM sources;
DROP TABLE sources;
ALTER TABLE new_sources RENAME TO sources;
CREATE TRIGGER sources_reject_new_holdout BEFORE INSERT ON sources WHEN new.is_holdout=1 BEGIN
    SELECT RAISE(ABORT,'holdouts are never imported; reserve them with dpe holdout reserve');
END;
CREATE TABLE new_import_runs(id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('seed', 'local_import', 'recording')),
    input_name TEXT NOT NULL,
    input_sha256 TEXT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('success', 'failed', 'unchanged')),
    counts_json TEXT,
    message TEXT);
INSERT INTO new_import_runs SELECT * FROM import_runs;
DROP TABLE import_runs;
ALTER TABLE new_import_runs RENAME TO import_runs;
PRAGMA legacy_alter_table=OFF;
CREATE TABLE vault (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    vault_kind TEXT NOT NULL CHECK(vault_kind IN ('public','family')),
    vault_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    access_mode TEXT NOT NULL DEFAULT 'local_only' CHECK(access_mode='local_only'),
    media_dir TEXT,
    vault_instance TEXT UNIQUE,
    ledger_seq INTEGER NOT NULL DEFAULT 0,
    ledger_sha256 TEXT
);
INSERT INTO vault(singleton,vault_kind,vault_id) VALUES(1,'public','public');
ALTER TABLE subjects ADD COLUMN subject_kind TEXT NOT NULL DEFAULT 'public_figure'
    CHECK(subject_kind IN ('public_figure','personal'));
CREATE TRIGGER subject_vault_insert BEFORE INSERT ON subjects
WHEN NEW.subject_kind <> (SELECT CASE vault_kind WHEN 'family' THEN 'personal' ELSE 'public_figure' END FROM vault)
BEGIN SELECT RAISE(ABORT,'subject kind is incompatible with this vault'); END;
CREATE TRIGGER subject_kind_immutable BEFORE UPDATE OF subject_kind ON subjects
WHEN NEW.subject_kind<>OLD.subject_kind
BEGIN SELECT RAISE(ABORT,'subject kind is immutable'); END;
CREATE TRIGGER vault_identity_lock BEFORE UPDATE OF vault_kind,vault_id ON vault
WHEN OLD.vault_kind='family' OR EXISTS(SELECT 1 FROM subjects)
BEGIN SELECT RAISE(ABORT,'vault identity is already established'); END;
CREATE TABLE persons (
    id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects(id),
    person_key TEXT NOT NULL, display_name TEXT NOT NULL, relationship TEXT,
    is_subject INTEGER NOT NULL DEFAULT 0 CHECK(is_subject IN (0,1)),
    UNIQUE(subject_id,person_key)
);
CREATE UNIQUE INDEX one_subject_person ON persons(subject_id) WHERE is_subject=1;
CREATE TABLE consent_events (
    id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects(id), person_key TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('capture','retention','transfer','identification','persona_use','cloning','posthumous')),
    action TEXT NOT NULL CHECK(action IN ('grant','revoke')),
    method TEXT NOT NULL CHECK(method IN ('signed_form','recorded_verbal','in_app')),
    evidence_sha256 TEXT, jurisdiction TEXT, recorded_by TEXT NOT NULL, note TEXT,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX consent_latest ON consent_events(subject_id,person_key,scope,id DESC);
CREATE TRIGGER consent_no_update BEFORE UPDATE ON consent_events
BEGIN SELECT RAISE(ABORT,'consent events are append-only'); END;
CREATE TRIGGER consent_no_delete BEFORE DELETE ON consent_events
BEGIN SELECT RAISE(ABORT,'consent events are append-only'); END;
CREATE TABLE viewers (
    viewer_key TEXT PRIMARY KEY NOT NULL, display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('owner','executor','family','guest'))
);
CREATE TABLE groups(group_key TEXT PRIMARY KEY NOT NULL);
CREATE TABLE group_members (
    group_key TEXT NOT NULL REFERENCES groups ON DELETE CASCADE,
    viewer_key TEXT NOT NULL REFERENCES viewers ON DELETE CASCADE,
    PRIMARY KEY(group_key,viewer_key)
);
CREATE TRIGGER last_owner_delete BEFORE DELETE ON viewers WHEN OLD.role='owner'
    AND NOT EXISTS(SELECT 1 FROM viewers WHERE role='owner' AND viewer_key<>OLD.viewer_key)
BEGIN SELECT RAISE(ABORT,'last owner cannot be removed'); END;
CREATE TRIGGER last_owner_update BEFORE UPDATE OF role ON viewers WHEN OLD.role='owner' AND NEW.role<>'owner'
    AND NOT EXISTS(SELECT 1 FROM viewers WHERE role='owner' AND viewer_key<>OLD.viewer_key)
BEGIN SELECT RAISE(ABORT,'last owner cannot be downgraded'); END;
CREATE TABLE access_log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, viewer_key TEXT NOT NULL,
    role TEXT NOT NULL, trust TEXT NOT NULL, command TEXT NOT NULL,
    subject_id TEXT, refs TEXT NOT NULL, external INTEGER NOT NULL DEFAULT 0
);
CREATE TRIGGER access_log_no_update BEFORE UPDATE ON access_log
WHEN dpe_log_redact()<>1 OR OLD.id<>NEW.id OR OLD.at<>NEW.at OR OLD.viewer_key<>NEW.viewer_key
    OR OLD.role<>NEW.role OR OLD.trust<>NEW.trust OR OLD.command<>NEW.command
    OR OLD.subject_id IS NOT NEW.subject_id OR OLD.external<>NEW.external
BEGIN SELECT RAISE(ABORT,'access log is append-only'); END;
CREATE TRIGGER access_log_no_delete BEFORE DELETE ON access_log
BEGIN SELECT RAISE(ABORT,'access log is append-only'); END;
CREATE TABLE deletion_ledger (
    seq INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, record TEXT NOT NULL
);
ALTER TABLE sources ADD COLUMN capture_start_utc TEXT;
ALTER TABLE sources ADD COLUMN captured_by TEXT;
ALTER TABLE sources ADD COLUMN recording_device_json TEXT;
ALTER TABLE sources ADD COLUMN utc_uncertainty_ms INTEGER;
ALTER TABLE sources ADD COLUMN clock_source TEXT;
ALTER TABLE sources ADD COLUMN device_boot_id TEXT;
ALTER TABLE sources ADD COLUMN recording_sha256 TEXT;
CREATE TRIGGER source_personal_insert BEFORE INSERT ON sources WHEN
    (NEW.source_type='personal_recording')<>(NEW.rights_status='consented_personal')
    OR (NEW.source_type='personal_recording')<>(SELECT subject_kind='personal' FROM subjects WHERE id=NEW.subject_id)
BEGIN SELECT RAISE(ABORT,'recording type and rights are incompatible with subject kind'); END;
CREATE TRIGGER source_personal_update BEFORE UPDATE ON sources WHEN
    (NEW.source_type='personal_recording')<>(NEW.rights_status='consented_personal')
    OR (NEW.source_type='personal_recording')<>(SELECT subject_kind='personal' FROM subjects WHERE id=NEW.subject_id)
BEGIN SELECT RAISE(ABORT,'recording type and rights are incompatible with subject kind'); END;
ALTER TABLE speakers ADD COLUMN person_id INTEGER REFERENCES persons ON DELETE SET NULL;
CREATE TABLE source_audience (
    source_id INTEGER NOT NULL REFERENCES sources ON DELETE CASCADE,
    group_key TEXT REFERENCES groups ON DELETE CASCADE,
    viewer_key TEXT REFERENCES viewers ON DELETE CASCADE,
    CHECK((group_key IS NULL)<>(viewer_key IS NULL)),
    UNIQUE(source_id,group_key), UNIQUE(source_id,viewer_key)
);
CREATE TABLE media_assets (
    id INTEGER PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES subjects,
    source_id INTEGER NOT NULL REFERENCES sources ON DELETE CASCADE,
    sha256 TEXT NOT NULL, rel_path TEXT NOT NULL, format TEXT NOT NULL,
    sample_rate INTEGER NOT NULL, channels INTEGER NOT NULL, duration_ms INTEGER NOT NULL,
    offset_ms INTEGER NOT NULL, playable INTEGER NOT NULL CHECK(playable IN (0,1)),
    state TEXT NOT NULL DEFAULT 'present' CHECK(state IN ('present','deleted','redacted'))
);
CREATE INDEX media_by_hash ON media_assets(sha256,state);
CREATE TABLE media_regions (
    asset_id INTEGER NOT NULL REFERENCES media_assets ON DELETE CASCADE,
    ordinal INTEGER NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
    boot_id TEXT, mono_start_sample INTEGER, mono_clock_hz INTEGER,
    PRIMARY KEY(asset_id,ordinal)
);
ALTER TABLE segments ADD COLUMN media_asset_id INTEGER REFERENCES media_assets ON DELETE SET NULL;
ALTER TABLE segments ADD COLUMN asr_confidence REAL CHECK(asr_confidence BETWEEN 0 AND 1);
CREATE TABLE quarantine (
    segment_id INTEGER PRIMARY KEY REFERENCES segments ON DELETE CASCADE,
    reasons TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','confirmed','reassigned','discarded')),
    resolved_by TEXT, resolved_at TEXT, note TEXT
);
CREATE TABLE recording_ids (
    name TEXT PRIMARY KEY NOT NULL,
    last_id INTEGER NOT NULL CHECK(last_id>=0)
);
