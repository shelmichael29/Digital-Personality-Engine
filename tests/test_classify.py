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
    for question in ("Compare colors", "Source?", "Who made you?"):
        assert not classify(question).advice_sensitive
