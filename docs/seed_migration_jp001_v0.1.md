# JP-001 seed mapping, version 0.1.0

| Input | Destination |
|---|---|
| subject.json id, display_name, slug | subjects fields of the same names. profile.json id must match. --subject-name supplies a descriptor fallback. |
| source_index id, title, url | sources.source_key, title, url |
| date | date_raw verbatim. Calendar year becomes date_value with year precision. 1999 (original) becomes 1999 with original-publication/audio-edition note. Undated and date not confirmed become NULL/unknown. Ongoing becomes NULL/ongoing. |
| type | notes preserves the original wording. Normalized types below. |
| coverage | coverage_note verbatim. Reviewed excerpt(s) → reviewed_excerpt. Metadata and description only and description only; not transcribed → description_only. Abstract only → abstract_only. Catalog only; not transcribed → catalog_only. |
| locator | locator_note verbatim, including S02's transcript timestamp |
| Missing rights | unknown, redistributable 0, seed metadata-only explanatory rights_note |
| principles id, topic, summary, status, caveat | principle_key, topic, summary, status, caveat. Review state starts unreviewed. |
| source_ids | one supports evidence row per reference with NULL segment and locator |
| CSV id, question, expected_behavior | case_key, question, expected_behavior. Kind smoke. Origin seed v0.1.0, synthetic. |
| expected_principles | comma-separated case-to-principle links. Empty means zero links. |
| profile.json, reasoning_framework.json, system_prompt.md, evaluation_protocol.md, collection_plan.md | five subject_assets with original content, filename, SHA-256 and version 0.1.0 |
| README.md, chatgpt_profile.md, search.py, knowledge.sqlite | immutable package references. The importer reads canonical JSON and CSV plus the three Markdown assets. |

| Original type | Source keys | Normalized type |
|---|---|---|
| Primary interview transcript | S01, S02 | interview_transcript |
| Primary interview republished on subject website | S03 | interview_transcript |
| Publisher description | S04, S05, S08 | publisher_description |
| Publisher description of audio edition | S07 | publisher_description |
| Publisher announcement with author statement | S06 | publisher_announcement |
| Lecture video | S09, S10 | lecture |
| Coauthored peer-reviewed study | S11 | research_paper |
| Official biography | S12 | biography |
| Podcast feed | S13 | podcast_feed |

All 12 seed files remain byte-identical. The imported records describe sources, without supplying passages or determining their redistribution rights.

S07 notes: `Publisher description of audio edition; original publication year; URL is the audio edition`.
