# Portable export

Run `dpe export --subject ID --out DIR` with an empty destination. Select formats with --formats json,text,sqlite and response mode with --mode. The manifest records the subject, mode, simulation label, engine and schema versions, counts and SHA-256 digest of each payload. Use --timestamp to reproduce the entire manifest.

JSON contains settings, instructions, source metadata, principles with evidence, and eligible text. The Markdown bundle contains the disclosure, instructions, principles with provenance and source index. The SQLite subset contains portable tables for the same records. The export builds fresh files, avoiding deleted pages or indexes from the working database.

Source text requires current import authorization and redistribution permission. Duplicate documents and holdout matches are excluded. Restricted evidence links retain metadata, with the excerpt cleared. Holdout signatures, anchor counts, rights events and sessions stay outside the package.

Each exported segment carries its speaker_label, is_subject flag and attribution_confidence. Unlabeled text has null speaker fields. Each exchange identifies its prompt and answer speakers. Only the answer side represents subject evidence. JSON exposes the sides in order, SQLite exposes them in exchange_sides, and the Markdown bundle labels each side before its text.
