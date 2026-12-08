"""The API keeps LiteLLM on its bundled price list, with no fetch from GitHub."""

from __future__ import annotations

import os


def test_importing_the_api_sets_litellms_local_price_list():
    import api.main  # noqa: F401

    assert os.environ.get("LITELLM_LOCAL_MODEL_COST_MAP") == "True"
