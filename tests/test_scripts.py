"""Run the end-to-end scripts under pytest.

The script is a long end-to-end flow against the real Beads CLI, so it runs in its own interpreter.
"""
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


@pytest.mark.integration
@pytest.mark.parametrize('script', ['smoke.py'])
def test_script(script):
    result = subprocess.run([sys.executable, str(TESTS / script)], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS' in result.stdout
