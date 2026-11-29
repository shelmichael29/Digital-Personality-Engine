import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from dpe import __version__
from dpe.db.connection import subject
from dpe.errors import DPEError
from .classify import classify
from .context import build_pack, corpus_end, external_pack
from .generate import grounded_reply
from .instructions import assemble
from .providers import select_provider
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


class Session:
    def __init__(self, db, sid, mode=None, provider=None, path=None, log=True):
        self.db, self.sid = db, sid
        self.name = subject(db, sid)["display_name"]
        self.settings = settings(db, sid)
        self.mode = mode or self.settings["response_mode"]
        self.provider_name = provider or os.getenv("DPE_PROVIDER") or "mock"
        self.provider = None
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
        if path and self.path.exists():
            for line in self.path.read_text().splitlines():
                record = json.loads(line)
                if record.get("subject_id") != sid:
                    raise DPEError("session: subject mismatch")
                if record["class"] != "sources_request":
                    self.previous = record

    def turn(self, question, disclose=False):
        if not question.strip():
            raise DPEError("question: empty")
        end = self.settings["corpus_end_override"] or corpus_end(self.db, self.sid)
        label = classify(question, end)
        kind = label.kind
        first = self.mode == "first_person"
        system, digest = assemble(self.db, self.sid, self.name, self.mode,
                                  self.settings["banned_phrases"])
        result = {"subject_id": self.sid, "question": question, "class": kind,
                  "mode": self.mode, "disclosure": self.disclosure if disclose else None,
                  "provider": None, "model": None, "engine_version": __version__,
                  "instructions_sha256": digest, "inferred": False, "checks": {},
                  "repair_attempted": False, "fallback_used": False, "evidence": []}
        if kind == "identity_check":
            answer = (f"No. I'm an AI simulation built from {self.name}'s documented public work, "
                      f"not {self.name} and not affiliated with them.\n" + self.disclosure)
        elif kind == "sources_request":
            if self.previous:
                info = {k: self.previous[k] for k in ("evidence", "inferred", "checks")}
                answer = json.dumps(info, ensure_ascii=False, indent=2)
                result.update(info)
            else:
                answer = "There is no previous answer in this session."
        elif kind == "post_corpus":
            answer = ("I don't have anything documented from that period, so I'd only be guessing."
                      if first else "There is no documented view from that period.")
            answer += f" The material this is built from runs to {end}."
        elif kind == "private_or_unknowable":
            answer = ("That isn't something documented anywhere I can draw on." if first else
                      "That detail is outside the subject's documented public work.")
        elif kind == "exact_quote_request":
            items = build_pack(self.db, self.sid, question, segments_only=True)[:3]
            result["evidence"] = [{**i, "text": i["text"][:300]} for i in items]
            answer = "\n".join(f'“{i["text"]}” ({i["source_title"]}, {i["locator"]})'
                               for i in result["evidence"]) or "No matching verbatim excerpts were found."
        else:
            pack = build_pack(self.db, self.sid, question)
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
                              pack if mock else external_pack(pack)))
                result.update(provider=self.provider.name, model=self.provider.model)
                answer = result["answer"]
                self.history.extend([{"role": "user", "content": question},
                                     {"role": "assistant", "content": answer}])
                self.history = self.history[-12:]
        if label.advice_sensitive and kind in {"novel_application", "documented_view"}:
            answer += "\n" + (self.settings["advice_note"] or
                             "This isn't a substitute for professional medical, legal or financial advice.")
        result["answer"] = answer
        secrets = [os.environ[k] for k in ("DPE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
                   if os.getenv(k)]
        if secrets:
            result = redact(result, secrets)
        if kind != "sources_request":
            self.previous = result
        if self.log:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf8") as stream:
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
        return result
