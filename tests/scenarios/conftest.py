"""The scenario tests. `ARBITER_DEEP=1` runs the generated ones at the size the enterprise bar asks for."""
import os

import pytest

DEEP = os.environ.get("ARBITER_DEEP") == "1"
NOT_MET: list[str] = []


@pytest.fixture(scope="session")
def deep():
    return DEEP


@pytest.fixture(scope="session")
def not_met():
    """Say that a criterion is not met. It is printed at the end of every run, so it cannot pass unnoticed."""
    return NOT_MET.append


def pytest_terminal_summary(terminalreporter):
    if NOT_MET:
        terminalreporter.section("enterprise bar: NOT MET (tests/scenarios/known_failures.yaml)")
        for line in sorted(NOT_MET):
            terminalreporter.line(line)
