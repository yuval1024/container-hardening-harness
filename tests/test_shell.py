"""Run ``shellcheck -S error`` over the shell scripts of the repository.

Skipped when shellcheck is not installed.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest
from helpers import REPO_ROOT, repo_files

SCRIPTS = [name for name in repo_files() if name.endswith(".sh")]
SHELLCHECK = shutil.which("shellcheck")


def test_shell_scripts_were_found():
    assert SCRIPTS, "no *.sh files found in the repository"


@pytest.mark.skipif(SHELLCHECK is None, reason="shellcheck is not installed")
@pytest.mark.parametrize("name", SCRIPTS)
def test_shellcheck_reports_no_errors(name):
    proc = subprocess.run([SHELLCHECK, "-S", "error", "-f", "gcc", name], cwd=REPO_ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
