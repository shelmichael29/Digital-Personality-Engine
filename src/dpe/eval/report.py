"""Deterministic summaries computed exclusively from persisted run artifacts."""

from collections import Counter, defaultdict
from statistics import fmean, median

from dpe.errors import DPEError

from .audit import human_scores
from .blind import RUBRIC
from .statistics import agreement, disagreement, paired_interval
from .storage import PRIVATE, atomic_text, inside, read_json, read_records, write_json


def summarize(values):
    counts = Counter(values)
    return dict(n=len(values), mean=fmean(values) if values else None,
                median=median(values) if values else None, distribution={str(k): counts[k] for k in range(3)})


def scores_by_reviewer(run):
    return {reviewer: {(row["item_id"], row["system"]): {key: int(row[key]) for key in RUBRIC}
                       for row in rows} for reviewer, rows in human_scores(run)}


def combined(scores):
    rows = defaultdict(list)
    for reviewer in scores.values():
        for pair, dimensions in reviewer.items():
            rows[pair].append(dimensions)
    return {pair: {dim: fmean(row[dim] for row in ratings) for dim in RUBRIC}
            for pair, ratings in rows.items()}


def table(rows, systems):
    return {system: {dim: summarize([row[dim] for row in rows.get(system, [])]) for dim in RUBRIC}
            for system in systems}


def grouped(rows):
    result = defaultdict(list)
    for (_, system), values in sorted(rows.items()):
        result[system].append(values)
    return result


def paired(left, right, seed):
    return {dim: paired_interval([left[item][dim] - right[item][dim]
                                 for item in sorted(left.keys() & right.keys())], seed)
            for dim in RUBRIC}


def by_system(scores, system):
    return {item: row for (item, name), row in scores.items() if name == system}


def rating_agreement(left, right):
    common = sorted(left.keys() & right.keys())
    return {dim: agreement((left[pair][dim], right[pair][dim]) for pair in common
                           if left[pair][dim] is not None and right[pair][dim] is not None)
            for dim in RUBRIC}


def reviewer_summary(reviews, systems):
    pooled = defaultdict(list)
    reviewer_tables = {}
    for reviewer, rows in reviews.items():
        data = grouped(rows)
        reviewer_tables[reviewer] = table(data, systems)
        for system, ratings in data.items():
            pooled[system].extend(ratings)
    left, right = (list(reviews.values()) + [{}, {}])[:2]
    disagreements = [dict(item_id=pair[0], system=pair[1],
                          gaps={dim: abs(left[pair][dim] - right[pair][dim]) for dim in RUBRIC})
                     for pair in sorted(left.keys() & right.keys())
                     if disagreement(left[pair], right[pair], RUBRIC)]
    return dict(per_reviewer=reviewer_tables, combined=table(pooled, systems),
                agreement=rating_agreement(left, right), disagreements=disagreements)


def fabrication_summary(findings, systems):
    counts = {system: {"auto": Counter(), "fabrication": Counter(), "contradiction": Counter()}
              for system in systems}
    for row in findings:
        system = counts[row["system"]]
        if row["source"] == "auto":
            system["auto"][row["check"]] += 1
        else:
            system[row["check"]][row["source"]] += 1
    return counts


def report(run):
    manifest = read_json(inside(run, "manifest.json"))
    items = read_records(inside(run, "items.jsonl"))[1]
    responses = read_records(inside(run, "responses.jsonl"))[1]
    findings = read_records(inside(run, "fabrication_log.jsonl"))[1]
    systems = manifest["systems"]
    reviews = scores_by_reviewer(run)
    means = combined(reviews)
    dpe = [row for row in responses if row["system"] == "dpe" and not row["error"]]
    data = dict(
        sample=dict(items=len(items), sources=len({item["source_key"] for item in items if item["source_key"]}),
                    reviewers=len(reviews), excluded=manifest["excluded"],
                    provider_errors=sum(bool(row["error"]) for row in responses),
                    deterministic_dpe=dict(Counter(row["class"] for row in dpe if row["deterministic"]))),
        item_index=[dict(item_id=item["item_id"], source_key=item["source_key"]) for item in items],
        human_scores=reviewer_summary(reviews, systems),
        paired_comparisons={f"dpe − {name}": paired(by_system(means, "dpe"), by_system(means, name),
                                                     manifest["seed"])
                            for name in ("prompt_only", "generic") if name in systems and "dpe" in systems},
        fabrication_counts=fabrication_summary(findings, systems),
        fabrication_entries=[{key: row[key] for key in ("item_id", "system", "check")} for row in findings],
        dpe_checks=dict(repair=sum(row["repair_attempted"] for row in dpe),
                        fallback=sum(row["fallback_used"] for row in dpe),
                        failures=dict(Counter(
                            check for row in dpe for attempt in row.get("failures", []) for check in attempt))),
        limitations=["Sample size limits precision.", "The evaluation covers a single subject.",
                     "Blinding is imperfect because deterministic DPE replies can be recognizable.",
                     "Scores measure rubric dimensions only."],
    )
    judge_file = inside(run, "judge", "scores.json")
    if judge_file.exists():
        judge = read_json(judge_file)
        scores = {(row["item_id"], row["system"]): row for row in judge["scores"]}
        data["LLM pre-scores, not human scores"] = dict(
            **judge, agreement_with_reviewers={reviewer: rating_agreement(scores, rows)
                                               for reviewer, rows in reviews.items()})
    write_json(inside(run, "report.json"), data)
    shareable = markdown(data)
    atomic_text(inside(run, "report_shareable.md"), shareable)
    private = ["# " + PRIVATE, shareable, "## Interview and response text"]
    answers = defaultdict(list)
    for row in responses:
        answers[row["item_id"]].extend([f'#### {row["system"]}', row["raw_text"]])
    for item in items:
        private.extend(["### " + item["item_id"], item["question"], item["context_note"],
                        item["reference_answer"], *answers[item["item_id"]]])
    private.append("## Fabrication and contradiction details")
    private.extend(f'{row["item_id"]} | {row["system"]} | {row["check"]} | {row["source"]}\n\n{row["span"]}'
                   for row in findings)
    atomic_text(inside(run, "report.md"), "\n\n".join(private) + "\n")
    return dict(items=len(items), reviewers=len(reviews))


def markdown(data):
    sections = ["# Evaluation report"]
    for section, value in data.items():
        title = section.replace("_", " ")
        sections.append("## " + title[0].upper() + title[1:])
        if section == "human_scores":
            for reviewer, tables in [*value["per_reviewer"].items(), ("Combined", value["combined"])]:
                sections.append(f"### {reviewer}")
                lines = ["| System | Dimension | n | Mean | Median | 0 | 1 | 2 |",
                         "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
                for system, dims in tables.items():
                    for dim, row in dims.items():
                        cells = [system, dim, row["n"], row["mean"], row["median"], *row["distribution"].values()]
                        lines.append("| " + " | ".join("—" if c is None else str(c) for c in cells) + " |")
                sections.append("\n".join(lines))
            value = {k: v for k, v in value.items() if k in ("agreement", "disagreements")}
        sections.append(markdown_values(value))
    return "\n\n".join(sections) + "\n"


def markdown_values(value, depth=0):
    if isinstance(value, dict):
        entries = value.items()
    elif isinstance(value, list):
        entries = (("", child) for child in value)
    else:
        return str(value) if value is not None else "undefined"
    lines = []
    for label, child in entries:
        indent = "  " * depth
        label = str(label) + " — " if label else ""
        if isinstance(child, (dict, list)) and child:
            lines.append(indent + "- " + (label.removesuffix(" — ") or "Entry"))
            lines.append(markdown_values(child, depth + 1))
        else:
            lines.append(indent + "- " + label + (markdown_values(child) or "none"))
    return "\n".join(lines)


def compare(run_a, run_b):
    left, right = [read_json(inside(run, "manifest.json")) for run in (run_a, run_b)]
    if (left["subject_id"] != right["subject_id"] or left["set"] != right["set"]
            or set(left["item_ids"]) != set(right["item_ids"])):
        raise DPEError("compare: runs must use the same set and item ids for the same subject")
    a, b = [combined(scores_by_reviewer(run)) for run in (run_a, run_b)]
    fields = ("engine_version", "corpus_snapshot_sha256", "prompt_template_sha256",
              "system_prompt_sha256", "model")
    return dict(direction="B minus A", manifest_differences=[key for key in fields if left[key] != right[key]],
                paired_differences={system: paired(by_system(b, system), by_system(a, system), right["seed"])
                                    for system in right["systems"] if system in left["systems"]})
