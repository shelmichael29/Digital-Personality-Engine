"""Run fresh sessions and preserve reproducible inputs and provider exposure."""

import math
import os
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from time import perf_counter

from dpe.db.connection import subject
from dpe.errors import DPEError
from dpe.models import ResponseMode
from dpe.runtime.providers import provider_external, select_provider
from dpe.vault.access import audit, bind_access, transfer_required
from dpe.runtime.session import Session, redact
from dpe.runtime.settings import settings

from .blind import normalize_answer
from .manifests import SYSTEMS, fingerprints, git_state, prompt_hashes, prompts, sha
from .sets import load_set
from .storage import (
    eval_root, identifier, inside, locked, read_json, read_records, records_hash,
    run_directory, write_json, write_records,
)


def utc():
    return datetime.now(timezone.utc)


def clean(value, provider=None):
    keys = [os.getenv(key) for key in ("DPE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")]
    keys.append(getattr(provider, "key", None))
    return redact(value, [key for key in keys if key])


def exposure_path(run):
    return inside(run.parents[2], run.parents[1].name, "exposure.jsonl")


def exposures(run):
    path = exposure_path(run)
    return read_records(path)[1] if path.exists() else []


def record_exposure(run, manifest, item_ids, provider, systems, **extra):
    rows = exposures(run)
    rows.append(clean(dict(time=utc().isoformat(), run_id=run.name, set=manifest["set"],
                           item_ids=item_ids, provider=provider.name, model=provider.model,
                           systems=systems, **extra), provider))
    write_records(exposure_path(run), rows)


class Generation:
    def __init__(self, provider, temperature, max_tokens, before_call):
        self.provider = provider
        self.name, self.model = provider.name, provider.model
        self.external = getattr(provider, "external", provider_external(provider.name))
        self.temperature, self.max_tokens = temperature, max_tokens
        self.before_call = before_call
        self.calls = 0
        self.usage = Counter()

    def generate(self, system, messages, max_tokens=None, temperature=None):
        self.before_call()
        self.calls += 1
        try:
            answer = self.provider.generate(system, messages, self.max_tokens, self.temperature)
        except Exception:
            raise DPEError("provider generation failed") from None
        if not isinstance(answer, str) or not answer.strip():
            raise DPEError("provider returned an empty or invalid answer")
        usage = getattr(self.provider, "usage", None)
        if isinstance(usage, dict):
            self.usage.update({key: count for key, count in usage.items() if type(count) is int and count >= 0})
        return answer


def response(db, item, system, manifest, texts, provider, before_call, access=None):
    question = item["question"]
    if item["context_note"]:
        question = f'Context: {item["context_note"]}\n\n{question}'
    generation = Generation(provider, manifest["temperature"], manifest["max_tokens"], before_call)
    session = Session(db, manifest["subject_id"], manifest["mode"], provider.name, log=False,
                      persist_instructions=False, provider_instance=generation, access=access)
    start = perf_counter()
    record = dict(system=system, item_id=item["item_id"], provider=provider.name, model=provider.model,
                  system_prompt_sha256=manifest["system_prompt_sha256"][system], error=None)
    raw = ""
    try:
        if system == "dpe":
            result = session.turn(question, disclose=True)
            raw = result["answer"]
            ids = result.get("evidence_ids", [e["id"] for e in result["evidence"]])
            record.update(result)
            record.update(evidence_ids=ids, deterministic=generation.calls == 0,
                          provider=provider.name, model=provider.model, runtime=result)
        else:
            raw = generation.generate(texts[system], [dict(role="user", content=question)])
    except DPEError:
        # Provider errors can echo either prompt or credentials.
        record["error"] = "generation failed"
    if generation.usage:
        record["token_counts"] = dict(generation.usage)
    return clean(dict(record, raw_text=raw, normalized_text=normalize_answer(raw, session.disclosure),
                      latency_ms=round((perf_counter() - start) * 1000, 3)), provider)


def verify(db, run, *, access=None):
    manifest = read_json(inside(run, "manifest.json"))
    sid, mode = manifest["subject_id"], manifest["mode"]
    if access:
        bind_access(db, access, external=manifest.get("external", False))
    unavailable = object()
    fields = {}
    fields.update(engine_version=unavailable, schema_version=unavailable, corpus_snapshot_sha256=unavailable)
    try:
        fields.update(fingerprints(db, sid))
    except DPEError:
        pass
    fields.update(set_sha256=unavailable, split=unavailable)
    try:
        header, _ = load_set(db, run.parents[2], sid, manifest["set"])
        fields.update(set_sha256=header["sha256"], split=header["split"])
    except DPEError:
        pass
    fields.update(prompt_template_sha256=unavailable, system_prompt_sha256=unavailable)
    if mode in tuple(ResponseMode):
        try:
            fields.update(prompt_hashes(*prompts(db, sid, mode, access=access, external=manifest.get("external", False))))
        except (DPEError, OSError):
            pass
    fields.update(item_ids=unavailable, items_sha256=unavailable)
    try:
        header, items = read_records(inside(run, "items.jsonl"))
        fields["item_ids"] = [item["item_id"] for item in items]
        if header.get("sha256") == records_hash(items):
            fields["items_sha256"] = header["sha256"]
    except DPEError:
        pass
    provider = manifest["provider"]
    fields["provider_rights_sha256"] = provider_rights_hash(provider)
    if provider == "mock":
        try:
            fields["mock_script_sha256"] = mock_script_hash(select_provider("mock"))
        except DPEError:
            fields["mock_script_sha256"] = unavailable
    return {key: "match" if manifest.get(key) == value else "mismatch" for key, value in fields.items()}


def provider_rights_hash(provider):
    rights = os.getenv("DPE_PROVIDER_RIGHTS")
    if provider == "mock" or rights is None:
        return None
    return sha(",".join(sorted(set(right.strip() for right in rights.split(",")))))


def mock_script_hash(provider):
    return records_hash([list(provider.script.items())])


def mock_for_system(provider, system):
    mock = deepcopy(provider)
    mock.plain_text = system != "dpe"
    if "__eval_systems__" in mock.script:
        scripts = mock.script.pop("__eval_systems__")
        if not isinstance(scripts, dict) or not isinstance(scripts.get(system, {}), dict):
            raise DPEError("MOCK_SCRIPT: invalid system script")
        mock.script.update(scripts.get(system, {}))
    return mock


def run_eval(db, args, *, access=None):
    origin = None
    if args.from_manifest:
        origin_dir = run_directory(os.path.dirname(args.from_manifest))
        if os.path.basename(args.from_manifest) != "manifest.json":
            raise DPEError("from-manifest: expected manifest.json")
        origin = read_json(inside(origin_dir, "manifest.json"))
        if origin.get("viewer_key"):
            from .cli import require_run_access

            require_run_access(db, access, origin, origin_dir)
        if not args.force and "mismatch" in verify(db, origin_dir, access=access).values():
            raise DPEError("from-manifest: inputs differ; run eval verify or pass --force")
        if not args.run_id:
            raise DPEError("from-manifest: --run-id is required")
    sid = identifier(origin["subject_id"] if origin else args.subject or "")
    name = identifier(origin["set"] if origin else args.set or "")
    root = eval_root(args.eval_dir or (origin_dir.parents[2] if origin else None), family_db=db if access else None)
    mode = origin["mode"] if origin else args.mode or settings(db, sid)["response_mode"]
    systems = origin["systems"] if origin else args.systems.split(",")
    if not systems or len(systems) != len(set(systems)) or set(systems) - set(SYSTEMS):
        raise DPEError("systems: expected unique names from generic,prompt_only,dpe")
    if mode not in tuple(ResponseMode):
        raise DPEError("mode: invalid response mode")
    header, items = load_set(db, root, sid, name)
    if header["split"] == "final" and not args.final:
        raise DPEError("final holdouts are reserved for M8; pass --final")
    selected = [item for item in items if item["include"]]
    if origin:
        index = {item["item_id"]: item for item in selected}
        if set(origin["item_ids"]) - index.keys():
            raise DPEError("from-manifest: a requested item is absent or excluded")
        selected = [index[item_id] for item_id in origin["item_ids"]]
    elif args.limit is not None:
        if args.limit < 1:
            raise DPEError("limit: expected a positive integer")
        selected = selected[:args.limit]
    personal = subject(db, sid).get("subject_kind") == "personal"
    provider_name = origin["provider"] if origin else args.provider or os.getenv("DPE_PROVIDER") or "mock"
    if personal:
        transfer_required(db, sid, provider_external(provider_name))
    provider = (select_provider(origin["provider"], model=origin["model"]) if origin
                else select_provider(args.provider))
    external = getattr(provider, "external", provider_external(provider.name))
    if personal:
        bind_access(db, access, external=external)
        transfer_required(db, sid, external)
        if external and header["split"] != "seed":
            raise DPEError("personal holdout transfer requires attributable questions")
    bundle_refs = [] if personal and "prompt_only" in systems else None
    texts, templates = prompts(db, sid, mode, access=access, external=external, bundle_refs=bundle_refs)
    selected = clean(selected, provider)
    temperature = origin["temperature"] if origin else args.temperature
    max_tokens = origin["max_tokens"] if origin else args.max_tokens
    if not math.isfinite(temperature) or temperature < 0 or max_tokens < 1:
        raise DPEError("temperature and max-tokens: expected nonnegative temperature and positive token limit")
    manifest = dict(**fingerprints(db, sid), **prompt_hashes(texts, templates),
                    set_sha256=header["sha256"], split=header["split"],
                    subject_id=sid, set=name, mode=mode, systems=systems,
                    item_ids=[item["item_id"] for item in selected], items_sha256=records_hash(selected),
                    provider=provider.name, model=provider.model, temperature=temperature, max_tokens=max_tokens,
                    provider_rights_sha256=provider_rights_hash(provider.name),
                    seed=origin["seed"] if origin else args.seed,
                    mock_script_sha256=mock_script_hash(provider) if provider.name == "mock" else None)
    # Only parsed, known options are recorded. Paths and free-form arguments can contain secrets.
    command = ["dpe", "eval", "run", "--subject", sid, "--set", name, "--systems", ",".join(systems),
               "--provider", provider.name, "--mode", mode, "--temperature", str(temperature),
               "--max-tokens", str(max_tokens), "--seed", str(manifest["seed"])]
    if origin:
        command.extend(["--from-manifest", "[path omitted]"])
    if args.eval_dir:
        command.extend(["--eval-dir", "[path omitted]"])
    if personal:
        instance = db.execute("SELECT vault_instance FROM vault").fetchone()[0]
        manifest.update(viewer_key=access.viewer_key, external=external, vault_instance=instance)
        audit(db, access, "eval run", sid, manifest["item_ids"], external=external)
    if bundle_refs is not None:
        manifest["prompt_only_refs"] = bundle_refs
    manifest = clean(manifest, provider)
    start = utc()
    run_id = identifier(args.run_id or f'{start:%Y%m%dT%H%M%S%fZ}-{name[:60]}-{records_hash([manifest])[:8]}')
    if personal and db.execute("""SELECT 1 FROM deletion_ledger l, json_each(l.record, '$.eval_runs') r
                                WHERE r.value=? LIMIT 1""", (f"eval/{sid}/runs/{run_id}",)).fetchone():
        raise DPEError("run: id reserved by a deletion tombstone")
    run = inside(root, sid, "runs", run_id)
    with locked(inside(root, sid)):
        return execute(db, args, run, manifest, command, start, selected, items, texts, provider, access=access)


def execute(db, args, run, manifest, command, start, selected, items, texts, provider, *, access=None):
    from .audit import write_audit

    manifest_file = inside(run, "manifest.json")
    responses_file = inside(run, "responses.jsonl")
    items_file = inside(run, "items.jsonl")
    old = []
    if run.exists():
        if not args.resume:
            raise DPEError("run: already exists; pass --resume")
        previous = read_json(manifest_file)
        if any(previous.get(k) != v for k, v in manifest.items()):
            raise DPEError("resume: manifest inputs differ")
        manifest = previous
        if items_file.exists() and records_hash(read_records(items_file)[1]) != manifest["items_sha256"]:
            raise DPEError("resume: stored items differ from manifest")
        if responses_file.exists():
            old = read_records(responses_file)[1]
    elif args.resume:
        raise DPEError("resume: run does not exist")

    completed = {(r["item_id"], r["system"]): r for r in old if r["error"] is None}
    pending = [(item, system) for item in selected for system in manifest["systems"]
               if (item["item_id"], system) not in completed]
    external_holdout = provider.name != "mock" and manifest["split"] != "seed"
    if external_holdout and manifest["split"] == "final" and not args.allow_reuse:
        exposed = {tuple(item_id.rsplit(":", 2)[-2:]) for row in exposures(run) for item_id in row["item_ids"]}
        if exposed.intersection((item["source_key"], str(item["ordinal"])) for item, _ in pending):
            raise DPEError("final holdouts already exposed; pass --allow-reuse")
    if not manifest_file.exists():
        commit, dirty = git_state()
        command.extend(["--run-id", run.name])
        command.extend(flag for flag in ("--final", "--allow-reuse", "--force") if getattr(args, flag[2:].replace("-", "_")))
        if args.limit is not None:
            command.extend(["--limit", str(args.limit)])
        manifest.update(git_commit_sha=commit, git_dirty=dirty, started_at=start.isoformat(),
                        ended_at=None, command=clean(command, provider),
                        excluded=dict(Counter(item["exclude_reason"] or "curated" for item in items
                                              if not item["include"])))
        write_json(manifest_file, manifest)
    if not items_file.exists():
        write_records(items_file, selected, sha256=manifest["items_sha256"])

    records = {(r["item_id"], r["system"]): r for r in old}
    sent = set()

    def ordered():
        return [records[pair] for item in selected for system in manifest["systems"]
                if (pair := (item["item_id"], system)) in records]

    for item, system in pending:
        item_id = item["item_id"]

        def before_call():
            if external_holdout and item_id not in sent:
                record_exposure(run, manifest, [item_id], provider, manifest["systems"])
                sent.add(item_id)

        pair_provider = mock_for_system(provider, system) if provider.name == "mock" else provider
        records[item_id, system] = response(db, item, system, manifest, texts, pair_provider, before_call, access=access)
        write_records(responses_file, ordered())
    rows = ordered()
    write_records(responses_file, rows)
    write_audit(db, run, manifest, rows, access=access)
    manifest["ended_at"] = utc().isoformat()
    write_json(manifest_file, manifest)
    return dict(run=str(run), run_id=run.name, responses=len(rows),
                errors=sum(r["error"] is not None for r in rows))
