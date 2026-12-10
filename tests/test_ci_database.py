import os

import pytest


def test_ci_sets_database_url():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("Only required in GitHub Actions")
    assert os.environ.get("HOMELAB_TEST_DATABASE_URL"), "CI must set HOMELAB_TEST_DATABASE_URL"
