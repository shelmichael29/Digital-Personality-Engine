from dpe.errors import DPEError
from .sets import build, curate, set_path
from .storage import eval_root, identifier, inside, read_records, records_hash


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


def smoke_items(db, sid):
    items = []
    for row in db.execute("""SELECT id,case_key,question,expected_behavior FROM evaluation_cases
        WHERE subject_id=? AND case_kind='smoke' ORDER BY case_key""", (sid,)):
        principles = [r[0] for r in db.execute("""SELECT p.summary FROM evaluation_case_principles e
            JOIN principles p ON p.id=e.principle_id WHERE e.case_id=? ORDER BY p.principle_key""", (row["id"],))]
        items.append(dict(item_id=row["case_key"], question=row["question"], include=1,
                          split="seed", source_key=None, context_note="", exclude_reason="",
                          reference_answer="\n".join([row["expected_behavior"], *principles])))
    return items


def load_set(db, root, sid, name):
    if name == "smoke":
        items = smoke_items(db, sid)
        return {"split": "seed", "sha256": records_hash(items)}, items
    header, items = read_records(set_path(root, sid, name))
    if header.get("sha256") != records_hash(items):
        raise DPEError("set: records do not match header hash")
    return header, items


def dispatch_eval(db, args):
    root = eval_root(args.eval_dir)
    if args.eval_action == "holdout":
        return build(db, root, args) if args.operation == "build" else curate(root, args)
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
