"""The stop switch, safe mode, quiet hours and the spend cap."""
from __future__ import annotations

from core import util
from core.log import activity, set_setting, setting


def stopped(store) -> bool:
    return bool((setting(store, "stop_switch", {}) or {}).get("on"))


def safe_mode(store) -> bool:
    return bool((setting(store, "safe_mode", {}) or {}).get("on"))


def halted(store) -> bool:
    """Reruns and outbound actions stop at once when either is on."""
    return stopped(store) or safe_mode(store)


def set_stop(store, on: bool, by: str, reason: str = "") -> None:
    set_setting(store, "stop_switch", {"on": bool(on), "by": by, "at": util.iso(), "reason": reason}, by)
    activity(store, by, "stop_switch.on" if on else "stop_switch.off", "", {"reason": reason})


def set_safe_mode(store, on: bool, by: str, reason: str = "") -> None:
    set_setting(store, "safe_mode", {"on": bool(on), "by": by, "at": util.iso(), "reason": reason}, by)


def reruns_allowed(store, cfg) -> str | None:
    """None when a rerun may run now, otherwise the closed-list reason it may not."""
    if halted(store):
        return "stopped"
    if not cfg.flag("reruns"):
        return "flag_off"
    if not cfg.sim and not cfg.flag("genie_one_mcp"):
        return "flag_off"
    quiet = cfg.get("budget.quiet_hours_utc") or []
    if cfg.get("budget.enforce_quiet_hours") and len(quiet) == 2:
        h = util.now().hour
        inside = quiet[0] <= h < quiet[1] if quiet[0] <= quiet[1] else (h >= quiet[0] or h < quiet[1])
        if not inside:
            return "quiet_hours"
    if spent_today(store) >= cfg.get("budget.rerun_spend_cap_per_day", 0):
        return "budget"
    return None


def _key() -> str:
    return "budget.spent." + util.iso()[:10]


def spent_today(store) -> float:
    """The day's spend, added up from the ledger. Any number of workers can spend at once and none is lost."""
    return round(store.total("spend", "amount", {"day": util.iso()[:10]}), 4)


def spend(store, amount: float) -> None:
    if amount:
        store.insert("spend", {"spend_id": util.new_id("sp"), "day": util.iso()[:10], "amount": float(amount), "time": util.iso()})
