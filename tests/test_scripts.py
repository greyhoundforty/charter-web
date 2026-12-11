"""Run the end-to-end scripts under pytest.

Each script is a long end-to-end flow that mutates shared state (PATH, a fake
bob binary), so each runs in its own interpreter. Splitting them into
per-behaviour tests can now use create_app(Settings(tmp_path)) fixtures.
"""
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


@pytest.mark.integration
@pytest.mark.parametrize('script', ['smoke.py', 'bob_chats.py'])
def test_script(script):
    result = subprocess.run([sys.executable, str(TESTS / script)], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS' in result.stdout
