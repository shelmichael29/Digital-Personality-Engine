# Importing authorized local files
Create the subject first. The complete working example is tests/fixtures/sample.json. Source keys are unique per subject. JSON keys at each level are closed to extensions.

| Object | Required | Optional |
|---|---|---|
| Manifest | manifest_version (integer 1), subject_id, source, nonempty files | speakers, is_holdout (boolean, default false) |
| Source | source_key, title, source_type, coverage, rights_status, rights_note, redistributable (boolean), date_raw or date_value | url, publisher, edition, identifiers (string mapping), coverage_note, locator_note, notes |
| File | path, format, transcript_method | language (default en) |
| Speaker label entry | display_name, role | none |

Use schema.md for the enum values. Text and markdown take not_applicable as transcript_method. Supply a nonempty speakers mapping for transcripts. Date values use YYYY, YYYY-MM or YYYY-MM-DD. Raw dates preserve original language. Rights notes document the basis of permission. Unknown and metadata_only block content ingestion. Paths are relative to the manifest directory. Absolute paths, parent traversal and escaping symlinks fail validation.

Transcript example with speakers FINCH (subject) and WREN (guest):

```text
[00:00:02] FINCH: A synthetic example.
A continuation of the same turn.
[00:00:07] WREN?: Another example.
```

Timestamps are optional. Each turn ends at the next turn's timestamp when available. A question mark marks low attribution and emits a warning. Human and publisher turns default to verified, ASR to high, and unknown methods to unknown. Unmapped labels fail the entire import.

UTF-8 BOM is accepted. Normalization uses NFC, LF, strips trailing whitespace per line and limits consecutive blank lines to two. Markdown headings set the section. A standalone `<!-- page: 8 -->` sets the following page. Paragraphs merge within each section and page up to --max-chars (default 1200). Oversized sentences split on whitespace and then by character when necessary. Character offsets refer to normalized Unicode text.

Use --dry-run for projected counts and --update-source when adding a different document to an existing key. Repeat imports retain one audit record per invocation.

Labels match `[A-Z][A-Z0-9_]{0,31}`. Exactly one mapped label has the subject role. Ordinary sentences containing a colon and bracketed annotations continue the preceding turn. Unknown uppercase labels and malformed timestamps fail validation. Interview transcripts, podcast episodes, lectures and videos require transcript format. A null date_value records unknown precision.

## Version 2

Use integer 2 for manifest_version. The v1 object and file fields above also apply. A v2 source may omit dates entirely. A true is_holdout is rejected in either version.

| Source field | Value and use |
|---|---|
| speaker_basis | Required for transcripts. Use labeled for identified turns, unlabeled for uncertain speakers, or single_speaker_verified for a lecture or video with exactly one subject speaker. |
| authored_by_subject | Required boolean for text and Markdown. Determines eligibility as subject evidence. |
| recording_date | Year, month, or day of recording. Implies recorded basis. |
| date_basis | recorded, published, aired, uploaded, or unknown. Required when only date_value is supplied. |
| alt_urls | Array of alternate source URLs. |
| topics | Array of topic names, normalized to lowercase slugs. |

Unlabeled transcripts remain low confidence even when every turn has a confident-looking label. They can be inspected with the any-speaker filter. Exchanges require labeled material.
