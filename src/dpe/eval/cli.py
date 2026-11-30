from contextlib import ExitStack

from dpe.models import ResponseMode
from dpe.errors import DPEError
from dpe.vault.access import audit, bind_access, transfer_required
from dpe.runtime.providers import provider_external

from .audit import merge_flags
from .blind import import_scores, sheets
from .judge import judge
from .report import compare, report
from .runs import run_eval, verify
from .sets import build, curate, load_set
from .storage import eval_root, identifier, inside, locked, read_json, run_directory


def register_eval(top, sub, command):
    actions = sub(command(top, "eval"), "eval_action")
    holdout = sub(command(actions, "holdout"), "operation")
    sets = sub(command(actions, "set"), "operation")
    for parent, name in ((holdout, "build"), (holdout, "curate"), (sets, "list"), (sets, "show")):
        cmd = command(parent, name)
        cmd.add_argument("--eval-dir")
        cmd.add_argument("--subject", required=True)
        if name != "list":
            cmd.add_argument("--set", required=True)
        if name == "show":
            cmd.add_argument("--show-text", action="store_true")
        if name == "curate":
            cmd.add_argument("file")
        if name == "build":
            for option in ("register", "holdout-dir"):
                cmd.add_argument("--" + option, required=True)
            cmd.add_argument("--split", required=True, choices=("dev", "final"))
            cmd.add_argument("--sources")
            cmd.add_argument("--min-answer-words", type=int, default=40)
            cmd.add_argument("--max-question-chars", type=int, default=1200)
            cmd.add_argument("--max-items-per-source", type=int, default=15)

    run = command(actions, "run")
    for option in ("subject", "set", "eval-dir", "provider", "run-id", "from-manifest"):
        run.add_argument("--" + option)
    run.add_argument("--systems", default="generic,prompt_only,dpe")
    run.add_argument("--mode", choices=list(ResponseMode))
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--limit", type=int)
    run.add_argument("--temperature", type=float, default=0)
    run.add_argument("--max-tokens", type=int, default=1024)
    for option in ("resume", "final", "allow-reuse", "force"):
        run.add_argument("--" + option, action="store_true")

    scores = sub(command(actions, "scores"), "operation")
    for parent, name in ((actions, "verify"), (actions, "sheets"), (scores, "import"),
                         (actions, "judge"), (actions, "report")):
        cmd = command(parent, name)
        cmd.add_argument("--run", required=True)
        if name == "sheets":
            cmd.add_argument("--reviewers", required=True)
            cmd.add_argument("--seed", type=int)
        elif name == "import":
            cmd.add_argument("--reviewer", required=True)
            cmd.add_argument("file")
        elif name == "judge":
            cmd.add_argument("--provider", required=True)
            cmd.add_argument("--model", required=True)
            cmd.add_argument("--judge-sees-reference", action="store_true")
    comparison = command(actions, "compare")
    comparison.add_argument("run_a")
    comparison.add_argument("run_b")


def run_only(args):
    return args.eval_action in {"sheets", "scores", "judge", "report", "compare"}


def exit_status(args, result):
    if args.eval_action in {"run", "judge"} and result["errors"]:
        return 2
    if args.eval_action == "verify" and "mismatch" in result.values():
        return 2
    return 0


def require_run_access(db, access, manifest, run):
    if not manifest.get("viewer_key"):
        return
    if db is None or access is None or access.viewer_key != manifest["viewer_key"]:
        raise DPEError("viewer required for personal subject")
    root = eval_root(run.parents[2], family_db=db)
    if run.parent != inside(root, identifier(manifest["subject_id"]), "runs"):
        raise DPEError("personal evaluation must stay inside the vault")
    instance = db.execute("SELECT vault_instance FROM vault").fetchone()[0]
    if not instance or instance != manifest.get("vault_instance"):
        raise DPEError("personal evaluation belongs to another vault")


def eval_run_paths(args):
    if getattr(args, "run", None):
        return [args.run]
    if args.eval_action == "compare":
        return [args.run_a, args.run_b]
    return []


def dispatch_eval(db, args, *, access=None):
    action = args.eval_action
    if action == "run":
        return run_eval(db, args, access=access)
    if action == "compare":
        left, right = run_directory(args.run_a), run_directory(args.run_b)
        for run in (left, right):
            manifest = read_json(inside(run, "manifest.json"))
            require_run_access(db, access, manifest, run)
            if manifest.get("viewer_key"):
                audit(db, access, "eval compare", manifest["subject_id"], [run.name])
        with ExitStack() as stack:
            for subject_dir in sorted({left.parents[1], right.parents[1]}):
                stack.enter_context(locked(subject_dir))
            return compare(left, right)
    if action in {"verify", "sheets", "scores", "judge", "report"}:
        run = run_directory(args.run)
        manifest = read_json(inside(run, "manifest.json"))
        require_run_access(db, access, manifest, run)
        if manifest.get("viewer_key"):
            external = action == "judge" and provider_external(args.provider)
            bind_access(db, access, external=external)
            transfer_required(db, manifest["subject_id"], external)
            if external and (not manifest.get("external") or manifest["split"] != "seed"):
                raise DPEError("external judging requires a transfer-consented seeded run")
            if action != "verify" and "mismatch" in verify(db, run, access=access).values():
                raise DPEError("personal eval permissions or inputs changed; start a new run")
            audit(db, access, "eval " + action, manifest["subject_id"], [run.name], external=external)
        if action == "judge":
            return judge(run, args.provider, args.model, args.judge_sees_reference)
        with locked(run.parents[1]):
            if action == "verify":
                return verify(db, run, access=access)
            if action == "sheets":
                seed = args.seed
                if seed is None:
                    seed = read_json(inside(run, "manifest.json"))["seed"]
                return sheets(run, args.reviewers.split(","), seed)
            if action == "scores":
                result = import_scores(run, args.reviewer, args.file)
                merge_flags(run)
                return result
            return report(run)
    root = eval_root(args.eval_dir, family_db=db if access else None)
    if action == "holdout":
        if access:
            if access.role != "owner":
                raise DPEError("owner required for personal holdout handling")
            audit(db, access, "eval holdout " + args.operation, args.subject, [args.set])
        with locked(inside(root, identifier(args.subject))):
            return build(db, root, args) if args.operation == "build" else curate(root, args)
    if access:
        if args.operation == "show" and args.set != "smoke" and access.role != "owner":
            raise DPEError("owner required for personal holdout handling")
        audit(db, access, "eval set " + args.operation, args.subject, [args.set] if args.operation == "show" else [])
    return show_sets(db, root, args)


def show_sets(db, root, args):
    if args.operation == "list":
        directory = inside(root, identifier(args.subject), "sets")
        names = ["smoke", *sorted(p.stem for p in directory.glob("*.jsonl"))]
    else:
        names = [args.set]
    results = []
    for name in names:
        header, records = load_set(db, root, args.subject, name)
        info = dict(set=name, split=header["split"], sha256=header["sha256"], count=len(records),
                    included=sum(r["include"] for r in records))
        if args.operation == "show":
            info["items"] = records if args.show_text else [r["item_id"] for r in records]
        results.append(info)
    return results
