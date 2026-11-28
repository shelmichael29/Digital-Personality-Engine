# JP-001 — Digital Personality Engine v0.1.0

## Quick start
Upload chatgpt_profile.md into a new chat or project, and ask it to use the included conversation instructions. The file contains the entire seed evidence set and source links. No fine-tuning required.

## Developer use
knowledge.sqlite holds the same seed records with a full-text index. Run `python search.py responsibility` from this directory (Python 3 with SQLite FTS5). The JSON files provide portable structured data. The system prompt is designed to be combined with retrieved records; it is not an API integration.

## Inventory
13 source references; 15 original principle records; 8 synthetic evaluation cases. Only selected public excerpts and descriptions were reviewed; no raw copyrighted corpus, full video transcriptions, or voice clone included. The database integrity, foreign keys, and a sample search were checked. Conversational accuracy has not been measured.

This is an independent, unofficial research prototype. No affiliation or endorsement. Do not distribute raw source content without rights.
