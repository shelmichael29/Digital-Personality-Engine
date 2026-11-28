# Foundation architecture
The CLI resolves the database from --db, DPE_DB, then ./data/dpe.sqlite. Each connection enables foreign keys and WAL and probes FTS5. Numbered migrations execute under a write lock. Subject-scoped natural keys are independent of integer joins.

Local import validates manifest fields, rights and path containment, decodes UTF-8, normalizes text, then assigns paragraph or turn spans. Segment bodies come directly from slices of normalized text. Documents hash normalized bytes. Segment hashes fold case to lowercase and collapse whitespace. The earliest matching segment within the subject becomes the duplicate target.

Imports use BEGIN IMMEDIATE. Errors roll back content before a separate failed audit record. Identical inputs leave content unchanged and append one unchanged audit record. Dry runs roll back both content and audit. Seed migration uses canonical JSON and CSV. The legacy SQLite file serves only as a test oracle.

Retrieval tokenizes user input, quotes each word and binds MATCH parameters. Independent BM25 lists break ties by row id. Search hides duplicate and held-out segments and any principle with held-out evidence. Subject-only transcript results require verified or high attribution. Source-level provenance retains the limits of the original evidence.
