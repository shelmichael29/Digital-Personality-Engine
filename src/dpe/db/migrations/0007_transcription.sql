ALTER TABLE vault ADD COLUMN external_asr_allowed TEXT;
CREATE TABLE transcription_runs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 subject_id TEXT NOT NULL REFERENCES subjects,
 source_id INTEGER NOT NULL REFERENCES sources ON DELETE CASCADE,
 engine_name TEXT NOT NULL,
 engine_version TEXT NOT NULL,
 asr_model TEXT,
 align_model TEXT,
 diarize_pipeline TEXT,
 model_revisions_json TEXT,
 model_lock_sha256 TEXT,
 device TEXT,
 compute_type TEXT,
 language TEXT,
 audio_ms INTEGER,
 wall_ms INTEGER,
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 speaker_mapping_json TEXT
);
CREATE TABLE segment_words(
 segment_id INTEGER NOT NULL REFERENCES segments ON DELETE CASCADE,
 ordinal INTEGER NOT NULL,
 text TEXT NOT NULL,
 start_ms INTEGER,
 end_ms INTEGER,
 probability REAL CHECK(probability IS NULL OR probability BETWEEN 0 AND 1),
 PRIMARY KEY(segment_id,ordinal)
);
