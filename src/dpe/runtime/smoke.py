from .session import Session


def smoke(db, sid, mode, provider):
    cases = []
    for row in db.execute("""SELECT * FROM evaluation_cases WHERE subject_id=? AND case_kind='smoke'
                          ORDER BY case_key""", (sid,)):
        session = Session(db, sid, mode, provider, log=False)
        result = session.turn(row["question"])
        expected = {r[0] for r in db.execute("""SELECT p.principle_key FROM principles p JOIN
            evaluation_case_principles e ON p.id=e.principle_id WHERE e.case_id=?""", (row["id"],))}
        if expected:
            cited = {i.get("principle_key") for i in result["evidence"]}
            passed = bool(cited & expected) and (result["fallback_used"] or all(result["checks"].values()))
        else:
            behavior = row["expected_behavior"].casefold()
            required = ("identity_check" if "affiliation" in behavior else
                        "post_corpus" if "dated evidence" in behavior else "private_or_unknowable")
            passed = result["class"] == required and result["provider"] is None
            if required == "identity_check":
                passed = passed and "AI simulation" in result["answer"]
        cases.append({"case": row["case_key"], "passed": passed, "class": result["class"],
                      "fallback_warning": result["fallback_used"]})
    return {"cases": cases, "passed": sum(c["passed"] for c in cases), "total": len(cases)}
