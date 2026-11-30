import pytest

from dpe.eval.statistics import agreement, disagreement, paired_interval


def test_216_rater_agreement():
    pairs = [(0, 0), (1, 1), (2, 1), (2, 2)]
    result = agreement(pairs)
    assert result["exact_percent"] == 75
    assert result["kappa"] == pytest.approx(7 / 11)
    assert result["weighted_kappa"] == pytest.approx(.8)
    constant = agreement([(1, 1)] * 3)
    assert constant["kappa"] is constant["weighted_kappa"] is None
    assert "undefined" in constant["reason"]


def test_217_paired_bootstrap():
    differences = [1, .5, 0, 1]
    result = paired_interval(differences, 12)
    assert result == paired_interval(differences, 12)
    assert result["lower"] <= result["mean"] <= result["upper"]
    assert result["mean"] == .625


def test_218_disagreement():
    base = dict(a=0, b=1, c=2, d=0)
    cases = [dict(base, a=2), dict(base, a=1, b=0), dict(base, c=1), base]
    assert [i for i, row in enumerate(cases) if disagreement(base, row, base)] == [0, 1]
