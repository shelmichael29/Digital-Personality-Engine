import os

import pytest

from dpe.runtime.smoke import smoke


@pytest.mark.live
@pytest.mark.skipif(os.getenv("DPE_LIVE") != "1", reason="manual provider smoke only")
def test_manual_provider_smoke(db, seed):
    provider = os.environ["DPE_PROVIDER"]
    assert provider in {"anthropic", "openai_compatible"}
    result = smoke(db, "JP-001", "first_person", provider)
    assert result["passed"] == result["total"] == 8
