import os
import shutil
import subprocess


def pytest_configure(config):
    """Use the fence image's disposable database where the environment names none."""
    if not os.environ.get("HOMELAB_TEST_DATABASE_URL") and shutil.which("test-database"):
        os.environ["HOMELAB_TEST_DATABASE_URL"] = subprocess.run(
            ["test-database"], capture_output=True, check=True, text=True, timeout=60
        ).stdout.strip()
