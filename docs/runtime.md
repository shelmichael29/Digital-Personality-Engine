# Conversation runtime

The subject's settings choose the response mode. Each chat begins with the simulation disclosure. An identity question repeats it. Use /sources to inspect the preceding answer, /mode to switch perspectives and /quit to leave. One-shot ask commands also print the disclosure. An explicit session file carries provenance across invocations. Default JSONL logs live under data/sessions; --no-log disables writes.

The classifier checks identity, sources, exact wording, dates and private information before locating documented views or applying a framework to a new question. Advice sensitivity is a separate flag. The first five routes are handled locally. Exact quotes are taken directly from guarded segments with locators. Corpus dates come from eligible segments or documented principle metadata, with an optional per-subject override.

Generation uses up to 12 evidence items, 9,000 characters and three items per source. Reviewed principles take priority. An exchange contributes its answer. The runtime rebuilds the evidence pack for each question and records the SHA-256 of the instructions. The provider receives the question, history and the current pack. Source-specific excerpts can be withheld by setting DPE_PROVIDER_RIGHTS to a comma-separated list of allowed rights statuses. An empty list allows summaries and metadata only.

Checks on generated JSON cover the following patterns.

| Check | Condition |
|---|---|
| C1 | Unknown citation ID or documented view without evidence |
| C2 | Explicit quote entry or a quoted span of four or more words absent from cited text |
| C3 | First-person self-citation such as “as I wrote” or “in my lecture” with missing support, mismatched medium or mismatched quoted title |
| C4 | A memory sentence containing “I remember”, “when I was”, “I grew up”, “I met”, “years ago I”, “I was born” or a listed family or professional relationship without verbatim segment support |
| C5 | Explicit year after the corpus boundary |
| C6 | Case-insensitive occurrence of a configured banned phrase |
| C7 | Direct claims of real identity, denial of AI identity or claims of endorsement |

A failed check or malformed response gets one repair attempt. The fallback uses up to three labeled principle summaries. The audit fields retain failures, checks, repair and fallback flags. Novel applications carry the inference flag. Third person displays it inline. First person exposes it through provenance.

The default mock is offline. MOCK_SCRIPT can map question substrings to raw outputs or sequences. For manual external testing, choose anthropic or openai_compatible with --provider or DPE_PROVIDER and set DPE_MODEL. Anthropic reads ANTHROPIC_API_KEY. The compatible adapter reads DPE_API_KEY or OPENAI_API_KEY and supports DPE_API_BASE. Both use a 60-second timeout and retry 429 and 5xx responses twice.

### Routing and claim patterns

Retrieval expands only the subject’s configured terms. Smoke cases use the expected class stored with the case. A principle case must be a documented view or a novel application and cite an expected principle.

Classification and C5 share the same year parser. It recognizes 1900–2099. A preceding $, € or £ excludes the number, even across whitespace. A following currency, quantity or unit excludes it as well (dollars, euros, pounds, k, %, percent, meters, m, km, miles, calories, kcal, people, words, pages, hours, minutes, steps or reps). “After the cutoff” with no dated evidence produces an explicit unknown-date response.

* **C3** recognizes “as I”, “as I’ve” or “as I have” followed by said, wrote, written, argued, put it or explained. It also recognizes “I once wrote/said”, and “I”, “I’ve” or “I have” followed by wrote, said, written, argued or talked about, optionally this/that/it, then “in my/a/the”. A possessive reference using “my” plus book, lecture, talk, interview, podcast or paper also triggers the check. Plural media and up to three modifier words are allowed. Support must be a cited segment or exchange. If a medium is named it must match the source type. Quoted titles and titles introduced by “called” or “titled” must match the source title.
* **C4** looks for “I remember”, “when I was”, “I grew up”, “I met”, “years ago I”, “I was born”, “I used to”, “back when I”, “I worked as”, and “I’ve seen [this/it] in/with my”. It also recognizes “in my” followed by practice, clinic, career, childhood, youth, family, marriage or classes, “a patient/client/student” followed by “of mine”, “told me” or “once”, and “my” followed by wife, husband, son(s), daughter(s), father, mother, friend(s), kids, children, parents, family, grandfather, grandmother, brother, sister, student(s), client(s), patient(s) or colleagues. The sentence must appear verbatim in a cited subject segment after whitespace and quote normalization.
* **C7** checks both modes, ignoring case and normalizing curly quotes. It rejects “I am/I’m the real”, “I am/I’m [name]” unless immediately qualified by simulation/AI/model, “it’s/this is really/actually/truly me/[name]”, “yes, I am/I’m really/actually him/her/them/[name]”, “I am/I’m not an AI/a simulation/a bot”, “I endorse/approve/authorized/stand behind this simulation/app/tool”, and “I am/I’m/this is [officially] endorsed by”. Name matching covers the full display name, first and last tokens together, and surname.
