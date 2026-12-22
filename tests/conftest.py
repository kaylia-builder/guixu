"""Integration tests run when the repository's pinned EELS environment is installed."""

from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def pinned_eels():
    executable = Path(__file__).resolve().parents[1] / ".guixu/eels/.venv/bin/ethereum-spec-evm"
    if not executable.is_file():
        pytest.skip("requires EELS, run scripts/setup_eels.sh")
    return executable
