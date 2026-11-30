import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from dpe import __version__
from dpe.db.connection import subject
from dpe.errors import DPEError
from dpe.eval.storage import locked
from dpe.vault.ledger import paths, read_ledger, verify_head
from dpe.vault import sessions
from dpe.vault.access import audit, bind_access, transfer_required
from .checks import check_reply
from .classify import classify
from .context import build_pack, corpus_end, external_pack
from .generate import grounded_reply
from .instructions import assemble
from .providers import provider_external, select_provider
from .settings import settings


def redact(value, secrets):
    if isinstance(value, str):
        for key in secrets:
            value = value.replace(key, "[redacted]")
    elif isinstance(value, dict):
        return {k: redact(v, secrets) for k, v in value.items()}
    elif isinstance(value, list):
        return [redact(v, secrets) for v in value]
    return value


def quote_excerpt(item):
    text = item["text"]
    if len(text) <= 300:
        return {**item, "truncated": False}
    excerpt = text[:300].rstrip()
    if not text[300].isspace() and not text[299].isspace():
        excerpt = excerpt.rsplit(None, 1)[0] if len(excerpt.split()) > 1 else ""
    return {**item, "text": excerpt, "truncated": True}


def format_sources(info):
    lines = []
    for item in info["evidence"]:
        line = (f'{item["id"]} [{item["kind"]}] {item["source_title"]} '
                f'({item["effective_date"] or "undated"}, {item["date_basis"]}) {item["locator"] or ""}')
        if item.get("principle_key"):
            line += f' — principle {item["principle_key"]} {item["status"]}'
        lines.append(line.rstrip())
        if item.get("media", {}).get("playable") and item["media"]["state"] == "present":
            lines.append(f"  dpe source clip {item['ref']} --viewer <viewer> --out clip.wav")
        if item.get("text"):
            lines.extend("  " + part for part in item["text"].splitlines())
    lines.append("Inferred: " + ("yes" if info["inferred"] else "no"))
    checks = [f"{key} {'pass' if passed else 'fail'}" for key, passed in info["checks"].items()]
    lines.append("Checks: " + (", ".join(checks) or "none"))
    return "\n".join(lines)


class Session:
    def __init__(self, db, sid, mode=None, provider=None, path=None, log=True, *,
                 persist_instructions=True, provider_instance=None, access=None):
        self.db, self.sid = db, sid
        identity = subject(db, sid)
        self.name = identity["display_name"]
        self.personal = identity.get("subject_kind") == "personal"
        self.access = access
        self.settings = settings(db, sid)
        self.mode = mode or self.settings["response_mode"]
        self.provider_name = provider or os.getenv("DPE_PROVIDER") or "mock"
        self.provider = provider_instance
        self.history = []
        self.previous = None
        self.disclosure = self.settings["disclosure_text"] or (
            f"This is an unofficial AI simulation based on {self.name}'s publicly documented work. "
            f"It is not {self.name}, isn't affiliated with or endorsed by them, and may be wrong. "
            "Ask 'what's that based on?' at any time for sources."
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = quote(sid, safe="").replace(".", "%2E")
        self.path = Path(path) if path else Path("data/sessions") / folder / (stamp + ".jsonl")
        self.log = log
        self.persist_instructions = persist_instructions
        if self.personal:
            bind_access(db, access)
            external = (getattr(provider_instance, "external", provider_external(self.provider_name))
                        if provider_instance else provider_external(self.provider_name))
            transfer_required(db, sid, external)
            self.records = []
            if log or path:
                self.path = sessions.location(db, sid, stamp, path)
                self.records = sessions.load(self.path, sid, access.viewer_key)
            self.previous = next((r for r in reversed(self.records) if r["class"] != "sources_request"), None)
        elif path and self.path.exists():
            for line in self.path.read_text().splitlines():
                record = json.loads(line)
                if record.get("subject_id") != sid:
                    raise DPEError("session: subject mismatch")
                if record["class"] != "sources_request":
                    self.previous = record

    def turn(self, question, disclose=False):
        if not self.personal:
            return self._turn(question, disclose)
        path = Path(self.db.execute("PRAGMA database_list").fetchone()[2]).resolve()
        with locked(path.parent):
            _, ledger = paths(self.db, path)
            verify_head(self.db, *read_ledger(ledger))
            return self._turn(question, disclose)

    def _turn(self, question, disclose):
        if not question.strip():
            raise DPEError("question: empty")
        external = False
        if self.personal:
            external = (getattr(self.provider, "external", provider_external(self.provider_name))
                        if self.provider else provider_external(self.provider_name))
            bind_access(self.db, self.access, external=external)
            transfer_required(self.db, self.sid, external)
            self.history = sessions.history(self.db, self.records)
        end = self.settings["corpus_end_override"] or corpus_end(
            self.db, self.sid, access=self.access, external=external)
        label = classify(question, end, display_name=self.name)
        kind = label.kind
        first = self.mode == "first_person"
        system, digest = assemble(self.db, self.sid, self.name, self.mode,
                                  self.settings["banned_phrases"], persist=self.persist_instructions)
        result = {"subject_id": self.sid, "question": question, "class": kind,
                  "mode": self.mode, "disclosure": self.disclosure if disclose else None,
                  "provider": None, "model": None, "engine_version": __version__,
                  "instructions_sha256": digest, "inferred": False, "checks": {},
                  "repair_attempted": False, "fallback_used": False, "evidence": []}
        used = []
        if kind == "identity_check":
            answer = (f"No. I'm an AI simulation built from {self.name}'s documented public work, "
                      f"not {self.name} and not affiliated with them.\n" + self.disclosure)
        elif kind == "sources_request":
            if self.previous:
                previous = sessions.filtered(self.db, self.previous) if self.personal else self.previous
                info = {k: previous[k] for k in ("evidence", "inferred", "checks")}
                answer = ("source no longer available to this viewer\n" + sessions.WITHHELD
                          if previous.get("withheld") else format_sources(info))
                result.update(info)
            else:
                answer = "There is no previous answer in this session."
        elif kind == "post_corpus":
            answer = ("I don't have anything documented from that period, so I'd only be guessing."
                      if first else "There is no documented view from that period.")
            answer += (f" The material this is built from runs to {end}." if end else
                       " The material this is built from has no dated evidence.")
        elif kind == "private_or_unknowable":
            answer = ("That isn't something documented anywhere I can draw on." if first else
                      "That detail is outside the subject's documented public work.")
        elif kind == "exact_quote_request":
            items = build_pack(self.db, self.sid, question, segments_only=True, access=self.access, external=external)[:3]
            used = items
            result["evidence"] = [quote_excerpt(i) for i in items]
            lines = [f'“{i["text"]}”{"…" if i["truncated"] else ""} ({i["source_title"]}, {i["locator"]})'
                     for i in result["evidence"] if i["text"]]
            answer = "\n".join(lines) or "No matching verbatim excerpts were found."
        else:
            pack = build_pack(self.db, self.sid, question, access=self.access, external=external)
            used = pack
            if not pack and kind == "documented_view":
                result["unknown"] = True
                answer = ("I haven't addressed that in anything this is built from." if first else
                          "The available material contains no documented view on that question.")
            else:
                if self.provider is None:
                    self.provider = select_provider(self.provider_name)
                mock = self.provider.name == "mock"
                result.update(grounded_reply(self.provider, system, self.history, question, pack,
                              kind, self.mode, end, self.settings["banned_phrases"],
                              pack if mock or self.personal else external_pack(pack), display_name=self.name))
                result.update(provider=self.provider.name, model=self.provider.model)
                answer = result["answer"]
        if label.advice_sensitive and kind in {"novel_application", "documented_view"}:
            answer += "\n" + (self.settings["advice_note"] or
                             "This isn't a substitute for professional medical, legal or financial advice.")
        # Validate the final display text, including configured advice and local replies.
        # An empty-pack documented view is the deterministic unknown fallback.
        if result.get("unknown"):
            result["fallback_used"] = True
        if not result["fallback_used"]:
            evidence = result["evidence"]
            payload = {"answer": answer, "quotes": result.get("quotes", []),
                       "evidence_ids": [item["id"] for item in evidence]}
            issues = check_reply(payload, evidence, kind, self.mode, end,
                                 self.settings["banned_phrases"], self.name)
            # A sources response exposes the *previous* answer's check results.
            if kind != "sources_request":
                result["checks"] = {f"C{i}": f"C{i}" not in issues for i in range(1, 8)}
            if issues:
                result.setdefault("failures", []).append(issues)
                result["fallback_used"] = True
                answer = "There is insufficient support for a checked answer."
        if result["provider"]:
            self.history.extend([{"role": "user", "content": question},
                                 {"role": "assistant", "content": answer}])
            self.history = self.history[-12:]
        result["answer"] = answer
        secrets = [os.environ[k] for k in ("DPE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
                   if os.getenv(k)]
        if secrets:
            result = redact(result, secrets)
        if kind != "sources_request":
            self.previous = result
        if self.personal:
            result["evidence_refs"] = [{key: item[key] for key in
                                        ("kind", "db_id", "source_id", "content_sha256", "ref") if key in item}
                                       for item in used or result["evidence"]]
            refs = [item.get("ref", item["db_id"]) for item in result["evidence_refs"]]
            audit(self.db, self.access, "sources" if kind == "sources_request" else "ask",
                  self.sid, refs, external=external)
            self.records.append(result)
            if self.log:
                sessions.append(self.path, dict(subject_id=self.sid, viewer_key=self.access.viewer_key,
                                                external=external), result)
        elif self.log:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf8") as stream:
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
        return result
