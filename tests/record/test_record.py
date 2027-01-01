"""The played fortnight of build.py against its record, in a process of its own: what ran before must not show in it.
A difference is not a fault by itself. It is something nobody has looked at."""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_nothing_a_fortnight_leaves_or_shows_has_changed_unseen():
    env = {k: v for k, v in os.environ.items() if not k.startswith("ARBITER_")} | {"ARBITER_MODE": "sim", "PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-m", "tests.record.build"], cwd=ROOT, env=env, capture_output=True, text=True)
    said = re.search(r"(\d+) lines differ from the record, of (\d+) in (\d+) parts", r.stdout)
    assert said, r.stderr[-3000:]
    assert int(said[2]) > 500_000 and int(said[3]) > 1200, "a record of almost nothing proves nothing"
    assert r.returncode == 0, f"{said[1]} lines differ. If they are right: python -m tests.record.build --write\n" + "\n".join(r.stdout.splitlines()[:60])
