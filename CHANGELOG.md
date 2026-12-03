# 0.5.3

Adds dash-aware WER normalization and exact compound matching, human reference annotations, verbatim, scorable and clean WER, and model-free scoring of saved hypotheses. Bench writes deletion metadata before hypothesis files. Schema stays at 7.

# 0.5.2

Reuses local ASR models for each command, adds locked offline NLTK sentence data and CPU thread control, and records stage timings, hardware facts, hypotheses and detailed benchmark metrics. Schema remains at 7.

# 0.5.1

Adds offline local transcription with explicit speaker assignment, private staging and deletion coverage, word timings and engine provenance, v2 recordings with unambiguous multi-file timelines, and local WER/DER benchmarks. WhisperX is an optional extra. Schema 7 adds transcription provenance, words and the external-ASR allow-list. Bench requires the correct vault, staging is owner/executor-only, and offline execution rejects attempted networking even when a library catches the error. Diarization-derived VAD preserves upstream chunk packing.

# 0.5.0

Adds isolated family vaults, append-only consent, private recording imports, speaker quarantine, viewer-gated retrieval and WAV clips. Schema 6 adds auditable local access, private session handling, and repairable deletion with a hash-chained restore ledger. Public vaults gain WebVTT and SRT imports.

# 0.4.0

Completes the evaluation harness partly merged in PR #4. Adds reproducible three-system runs, private holdout and exposure tracking, blind reviewer scoring, optional judge pre-scores, and private and shareable reports. The database schema stays at 5.

# 0.3.0

Round 1 moves query expansion and smoke expectations into subject data, strengthens identity, citation, memory and year checks, and preserves interview attribution in portable exports. CLI answers now present readable provenance and mark shortened quotations.

Adds subject response modes, offline grounded conversations, provenance and generation checks, provider adapters, smoke evaluation and rights-filtered export. Schema 5 initializes settings for existing and new subjects.

# 0.2.0

Schema 4 backfills passage anchors and subject-level document counts. Import and search suppress recurring boilerplate and identify the reason for containment refusals.

Adds local transcript batch intake, holdout reservations, audited rights assignments, explicit attribution and date basis, URL and MinHash duplicate handling, question–answer search, tags, and verbatim principle evidence. Schema migration 0002 upgrades M1 databases.

# 0.2.0a1

Initial SQLite schema, legacy seed migration, local text and transcript ingestion, and provenance-aware lexical search.

M1 pre-release databases are disposable. To recover an affected database, delete it and re-import from the original sources. Any future schema migration needed to repair existing data belongs in M2.

Round 1 adds schema 3, trigram review pairs and bidirectional holdout containment. Legacy miscellaneous text requires explicit authorship for subject evidence. Partial intake returns exit 2 with its summary; warnings use one stderr line per diagnostic.
