# Local transcript intake

Place catalog.csv at the batch root. Each catalog key must have a matching sources/<source_key>/manifest.json and local content files. Reserve private materials separately. Intake examines sources/ and does not traverse holdout/.

## Catalog

Use each of these headers once, in any order:

```csv
source_key,title,publisher,url,alt_urls,date_value,recording_date,source_type,duration_min,word_count,subject_word_share,speakers_count,transcript_method,asr_tool,completeness,has_timestamps,uncertain_turns,topics,obtained_on,obtained_from,rights_terms_seen,sha256,notes
```

Use the raw transcript.txt SHA-256. Topics are separated by semicolons. Leave unmeasured speaker counts and shares blank. Completeness is full or partial. Distinguish recording dates from dates of publication, airing, or upload.

## Workflow

1. Reserve holdout keys with `dpe holdout reserve --subject ID REGISTER.csv`. The required columns are source_key,sha256,date_value,reason_selected,reserved_on,reserved_by. An optional url adds a matching signal. To derive a signature in memory, supply --files DIR with DIR/<source_key>/transcript.txt. Only identity signals enter the registry.
2. Prepare rights.csv with source_key,rights_status,rights_note,redistributable. The assigned row overrides manifest rights. Unknown and metadata_only cannot authorize import.
3. Run `dpe intake validate DIR --json`. It reports schema, missing folders, manifest, checksum, URL and near-duplicate problems. Warnings identify unmeasured speaker statistics, suspicious recording dates and possibly multi-speaker lectures.
4. Run `dpe intake import DIR --subject ID --rights rights.csv`. Use --dry-run for a preview and --continue-on-error to skip rejected rows. Each eligible source commits independently.
5. Use rights set or rights apply to change access. Revocation hides content from search without erasing the source. Use exchange show to inspect the prompt, answer and locators together. Only the answer side supplies subject evidence.


The original 128-permutation word 5-gram signature still marks duplicates automatically at estimated Jaccard 0.8. Independent 256-permutation word 3-gram signatures tolerate more word substitutions between speech recognition systems. Estimates from 0.4 inclusive to 0.8 exclusive create a human-review pair; list these with `dpe duplicates list --subject ID`. A review pair alone leaves both documents searchable.

Holdouts refuse estimated trigram Jaccard of at least 0.5, or containment of at least 0.5 in either direction. For shingle counts A and B, estimated overlap is J(A+B)/(1+J). Dividing that overlap by the respective count gives directional containment, capped at 1. Re-run reserve with --files for older holdouts to add these signals. Intake exits 2 after printing its summary whenever sources are skipped.

Passage refusal requires at least three distinct shared 128-word anchors. Their positions in the incoming document must span at least 173 words, so one shared passage of up to 300 words cannot alone cause an anchor refusal. Anchors present in at least two non-holdout documents for the subject are ignored. The refusal names the holdout key and the number of eligible anchors. Whole-document Jaccard and containment thresholds still apply independently.
