"""The entry point of every job, run the way the platform runs a Python file: the text of it, in a process where `__file__` is not set."""
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def run(code, *args, cwd):
    return subprocess.run([sys.executable, "-c", code, *args], cwd=cwd, capture_output=True, text=True, timeout=100, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"ARBITER_MODE": "sim"})


def test_a_job_finds_its_own_code_without_a_file_name(tmp_path):
    entry = str(ROOT / "jobs" / "run.py")
    compiled = f"import sys; exec(compile(open({entry!r}).read(), {entry!r}, 'exec'), {{'__name__': 'task'}}); print('agents' in sys.modules)"
    told = f"import sys; sys.argv = [{entry!r}]; exec(open({entry!r}).read(), {{'__name__': 'task'}}); print('agents' in sys.modules)"
    for how in (compiled, told):            # the code knows its own name; or it does not, and the first argument is the path
        r = run(how, cwd=tmp_path)
        assert r.returncode == 0 and r.stdout.strip().endswith("True"), r.stderr[-600:]


def test_every_task_of_the_bundle_starts_there():
    found = set()

    def walk(x):
        if isinstance(x, dict):
            found.update([x["python_file"]] if "python_file" in x else [])
            [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
    walk(yaml.safe_load((ROOT / "databricks.yml").read_text()))
    assert found == {"jobs/run.py"}
