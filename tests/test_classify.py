from datetime import date

from dpe.runtime.classify import classify


def test_93_classification_table():
    examples = {
        "identity_check": ["Are you really him, and what do you think of 2031?", "Is this actually her?",
                           "Am I talking to her?", "Are you an AI?", "Who made you?"],
        "sources_request": ["What's that based on?", "Source?", "Where did you say that?", "Cite it", "Show sources"],
        "exact_quote_request": ["What were your exact words?", "Give the exact quote", "Verbatim please",
                                "Repeat it word for word", "What was the exact wording?"],
        "post_corpus": ["Events in 2031?", "What about 2028?", "This year?", "Recently?", "Last month?"],
        "private_or_unknowable": ["Your private opinion of me?", "What do you think of me?", "Diagnose me",
                                  "Describe an unrecorded conversation", "What did you say in private?"],
        "documented_view": ["What do you think of craft?", "What did you argue?", "Your position on craft?",
                            "What have you said about craft?", "What do you believe?"],
        "novel_application": ["How do I learn?", "Apply it to gardening", "Explain a dial",
                              "Compare these ideas", "Could this help a team?"],
    }
    for kind, questions in examples.items():
        for question in questions:
            result = classify(question, "2020", date(2026, 11, 28))
            assert result.kind == kind, question
            assert all(result.kind != other for other in examples if other != kind)
    for token in ("medical", "legal", "financial", "medication", "lawsuit"):
        assert classify(f"What do you think of {token} advice?").advice_sensitive
    for token in ("doctor prescription antidepressant antidepressants dose dosage therapy therapist symptoms "
                  "sue lawyer attorney contract custody divorce taxes stocks crypto mortgage loan debt retirement").split():
        assert classify(f"Should I consider {token}?").advice_sensitive
    assert classify("Are you really saying responsibility beats happiness?").kind != "identity_check"
    for question in ("Are you really him?", "Are you actually Vale?", "Are you really Rowan Vale?"):
        assert classify(question, display_name="Rowan Vale").kind == "identity_check"
    for question in ("Compare colors", "Source?", "Who made you?"):
        assert not classify(question).advice_sensitive


def test_123_years(db, sample):
    from dpe.runtime.checks import check_reply
    from dpe.runtime.session import Session

    question = "Should I invest 5000 dollars in my business?"
    assert classify(question, "2021").kind == "novel_application"
    assert classify(question, "2021").advice_sensitive
    for text in ("I run 1500 meters a day", "Is 2000 calories enough?", "After 2031 steps",
                 "It costs $ 2031", "2031%", "2031km", "€2031", "£2031", "2031 people"):
        assert classify(text, "1999").kind != "post_corpus"
        assert "C5" not in check_reply(dict(answer=text, quotes=[], evidence_ids=[]), [],
                                       "novel_application", "first_person", "1999", [])
    assert classify("What did you think in 2023?", "2021").kind == "post_corpus"
    answer = Session(db, "TEST-001", log=False).turn("What happened after the cutoff?")
    assert "has no dated evidence." in answer["answer"]
