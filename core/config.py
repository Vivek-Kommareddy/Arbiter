"""The one configuration file, plus the runtime overrides an admin sets in the app."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
LEAST_GROUP = 5         # the floor under the floor: no setting makes Arbiter speak about fewer people
DEFAULT_PATH = ROOT / "config" / "arbiter.yaml"

# Sections an admin may override at runtime (stored in the `settings` table).
# What a row in the settings table may override. Where Arbiter sends requests (`endpoints`) and which identities it
# uses are fixed at deploy: someone who can write the settings table must not be able to redirect a token.
RUNTIME_SECTIONS = ("sources", "features", "approval", "roles", "thresholds", "budget", "models", "queue", "slo", "intake")


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Config:
    def __init__(self, data: dict, path: Path | None = None):
        self.data = data
        self.path = path

    @classmethod
    def load(cls, path: str | os.PathLike | None = None, overrides: dict | None = None) -> "Config":
        p = Path(path or os.environ.get("ARBITER_CONFIG") or DEFAULT_PATH)
        data = yaml.safe_load(p.read_text()) or {}
        # A deployment target sets these few values; everything else stays in the file.
        for env, (section, key) in {"ARBITER_MODE": ("deployment", "mode"), "ARBITER_CLOUD": ("deployment", "cloud"), "ARBITER_REGION": ("deployment", "region"),
                                    "ARBITER_ENVIRONMENT": ("deployment", "environment")}.items():
            if os.environ.get(env):
                data.setdefault(section, {})[key] = os.environ[env]
        if os.environ.get("ARBITER_CATALOG"):
            data["catalog"] = os.environ["ARBITER_CATALOG"]
        elif (data.get("deployment") or {}).get("mode") != "sim" and not overrides:
            # In a workspace the catalog is always named by the deployment. A silent default would let the app
            # and the jobs read and write different catalogs.
            raise RuntimeError("ARBITER_CATALOG is not set: the deployment must name the catalog (bundle variable `catalog`)")
        # Install-time values: the person installing the app gives the source table locations, the people in
        # each role and the model endpoints as bundle variables, which reach the app and jobs as these names.
        for name in ("traces", "annotations", "audit", "table_changes", "directory"):
            if os.environ.get(f"ARBITER_SOURCE_{name.upper()}"):
                data.setdefault("sources", {}).setdefault(name, {})["location"] = os.environ[f"ARBITER_SOURCE_{name.upper()}"].strip()
        for role in ("admins", "approvers", "reviewers", "governance"):
            if os.environ.get(f"ARBITER_{role.upper()}"):
                data.setdefault("roles", {})[role] = [x.strip() for x in os.environ[f"ARBITER_{role.upper()}"].split(",") if x.strip()]
        for who in ("intake", "app", "verifier", "seal", "erasure"):       # the real principals, named at deploy; the file holds placeholders
            if os.environ.get(f"ARBITER_{who.upper()}_SP"):
                data.setdefault("identities", {})[who] = os.environ[f"ARBITER_{who.upper()}_SP"].strip()
        if os.environ.get("ARBITER_VERIFIER_JOB_ID"):
            data.setdefault("endpoints", {})["verifier_job_id"] = os.environ["ARBITER_VERIFIER_JOB_ID"].strip()
        for purpose in ("default", "analyst", "brief", "judge"):
            if os.environ.get(f"ARBITER_MODEL_{purpose.upper()}"):
                data.setdefault("models", {})[purpose] = os.environ[f"ARBITER_MODEL_{purpose.upper()}"].strip()
        if overrides:
            data = _merge(data, overrides)
        floor = (data.get("privacy") or {}).get("min_group_size")
        if floor is None and data.get("privacy"):           # a floor left blank is no floor of nothing: it is as if the line were not there
            data = {**data, "privacy": {k: v for k, v in data["privacy"].items() if k != "min_group_size"}}
        if floor is not None and (type(floor) is not int or floor < LEAST_GROUP):       # left out, the shipped number holds
            raise ValueError(f"privacy.min_group_size must be a whole number of {LEAST_GROUP} or more: no figure may be about fewer people")
        return cls(data, p)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def with_overrides(self, overrides: dict) -> "Config":
        return Config(_merge(self.data, overrides), self.path)

    # -- conveniences ---------------------------------------------------------
    @property
    def sim(self) -> bool:
        return self.get("deployment.mode") == "sim"

    @property
    def cloud(self) -> str:
        return self.get("deployment.cloud", "azure")

    def flag(self, name: str) -> bool:
        """A switch is on only when its value is exactly true. The text "true", 1 or "false" switches nothing on."""
        return self.get(f"features.{name}", False) is True

    def setting(self, dotted: str) -> Any:
        """A setting, or what the file in the repository says where this configuration leaves it out. Left blank it is nothing, such as no limit. The code holds no second copy of a number."""
        return self.get(dotted, SHIPPED.get(dotted))

    def nonzero(self, dotted: str) -> Any:
        """The same for a number that means nothing at zero, such as a number of days to keep a text."""
        return self.get(dotted) or SHIPPED.get(dotted)

    def threshold(self, name: str, default: float | None = None) -> float:
        return self.get(f"thresholds.{name}", SHIPPED.get(f"thresholds.{name}", default))

    def compliance(self) -> dict:
        p = ROOT / "config" / f"compliance.{self.cloud}.yaml"
        return yaml.safe_load(p.read_text()) if p.exists() else {}


SHIPPED = Config(yaml.safe_load(DEFAULT_PATH.read_text()))


def effective(cfg: Config, store) -> Config:
    """Configuration with the admin's runtime settings applied on top of the file."""
    over = {}
    for row in store.select("settings", {"key": ("in", list(RUNTIME_SECTIONS))}):      # only the override rows, not every setting
        key = row["key"]
        if key in RUNTIME_SECTIONS and isinstance(row["value"], dict):
            over[key] = row["value"]
    return cfg.with_overrides(over) if over else cfg
