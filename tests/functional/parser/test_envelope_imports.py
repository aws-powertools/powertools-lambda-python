import os
import subprocess
import sys
from pathlib import Path

import pytest


def run_probe(scenario: str):
    project_root = Path(__file__).parents[3]
    probe = Path(__file__).with_name("_envelope_import_probe.py")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)
    result = subprocess.run(
        [sys.executable, str(probe), scenario],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("scenario", ["one_envelope", "exports", "star"])
def test_envelope_imports(scenario):
    run_probe(scenario)
