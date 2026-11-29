"""Generate, validate, repair once and return a grounded fallback on failure."""

import json

from .checks import check_reply, parse_reply


def grounded_reply(provider, system, history, question, pack, question_class,
                   mode, corpus_end, banned, provider_pack=None, display_name=""):
    visible = pack if provider_pack is None else provider_pack
    request = json.dumps({"question": question, "evidence": visible}, ensure_ascii=False)
    messages = [*history[-12:], {"role": "user", "content": request}]
    failures = []
    for attempt in range(2):
        raw = provider.generate(system, messages, 1024, 0.3)
        try:
            reply = parse_reply(raw)
            issues = check_reply(reply, visible, question_class, mode, corpus_end, banned, display_name)
        except ValueError:
            issues = {"structure": ["invalid JSON or response schema"]}
        if not issues:
            break
        failures.append(issues)
        if not attempt:
            messages.extend([{"role": "assistant", "content": raw},
                             {"role": "user", "content": "Repair these checks: " + json.dumps(issues)}])
    fallback = len(failures) == 2
    if fallback:
        summaries = [item for item in pack if item["kind"] == "principle"][:3]
        intro = ("I'd rather not put words in my own mouth on that one."
                 if mode == "first_person" else "The available evidence supports only a summary.")
        answer = intro + (" Here's what's actually documented:" if summaries else "")
        for item in summaries:
            answer += f"\nSummary [{item['id']}]: {item['text']}"
        reply = dict(answer=answer, evidence_ids=[item["id"] for item in summaries],
                     quotes=[], inferred=False)
    cited = [i for i in pack if i["id"] in reply["evidence_ids"]]
    inferred = reply["inferred"] or question_class == "novel_application" or not any(
        i["kind"] == "segment" or (i["kind"] == "principle" and i.get("review_state") == "reviewed")
        for i in cited
    )
    if inferred and mode == "third_person" and not reply["answer"].startswith("Inferred application:"):
        reply["answer"] = "Inferred application: " + reply["answer"]
    return {**reply, "inferred": inferred, "evidence": cited, "repair_attempted": bool(failures),
            "fallback_used": fallback, "failures": failures,
            "checks": {f"C{i}": f"C{i}" not in issues and "structure" not in issues for i in range(1, 8)}}
