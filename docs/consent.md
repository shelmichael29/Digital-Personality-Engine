# Consent

Consent is specific to a person, subject, and scope. The most recent event for a scope controls current permission. Grants and revocations append events. A grant can reference a signed form, recorded verbal consent, or an in-app decision. `--evidence FILE` records the SHA-256 of the file. Keep the original evidence under the operator's own custody.

| Scope | What it controls |
| --- | --- |
| `capture` | Import requires it for each identified participant. Revocation removes that person's turns and redacts all copies of audio containing their voice. |
| `retention` | Import and continued storage require it. Revocation has the same deletion effects as capture revocation. |
| `transfer` | An external AI request requires the subject's grant and consent from each person whose segment is sent. Unknown speakers have no grant and stay local. Revocation takes effect on the next call. |
| `identification` | Recorded for future automated identification work. Package labels and explicit person keys are supplied by the trusted local operator. |
| `persona_use` | Subject turns become eligible as subject evidence while active. Revocation withholds the evidence and triggering history on subsequent use. A later grant can restore eligibility. |
| `cloning` | Recorded for a future voice milestone. |
| `posthumous` | Recorded for future inheritance and posthumous access workflows. |

The mock is local. Anthropic is external. An OpenAI-compatible base URL is local only when its host is `localhost`, a loopback IPv4 address in `127.0.0.0/8`, or IPv6 `::1`. Other hosts are external. The engine classifies these URLs without resolving arbitrary hostnames. Family model requests and saved turns are gated against the current permissions before each turn.

```sh
dpe consent grant --subject FAM-T001 --person FINCH --scope retention --method signed_form \
  --viewer OWNER --evidence /path/to/synthetic-consent.txt
dpe consent list --subject FAM-T001 --person FINCH --viewer OWNER
dpe consent history --subject FAM-T001 --person FINCH --viewer OWNER
```

Administrative changes require an explicit owner or executor viewer. The fixture walkthrough uses only synthetic consent decisions and the local mock. [Recording walkthrough](recordings.md)

A loopback URL forwarded to another machine through a tunnel still counts as local. The owner is responsible for where that endpoint sends personal content.

## Transcription

Local transcription requires capture and retention from every identified participant before reading audio. Mapping anonymous engine labels is an explicit owner or executor action. Unmapped speakers remain recording-local unknowns. Persona-use consent continues to gate subject evidence after import.

An external transcriber additionally requires active capture, retention and transfer from every declared participant and the subject, a vault allow-list entry, and zero unknown participants. The registry enforces these gates before opening audio. An external result with more speakers than declared is discarded and logged by recording id. No hosted adapter ships in 0.5.1.
