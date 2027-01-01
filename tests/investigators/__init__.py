"""Proof for the investigators. ARBITER_DEEP=1 runs the generated tests at full size."""
import os

DEEP = os.environ.get("ARBITER_DEEP") == "1"
