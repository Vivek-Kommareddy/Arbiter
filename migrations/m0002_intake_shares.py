"""Shares move from one setting, which grew with every share ever made, to a row each in `intake_shares`."""


def run(store) -> int:
    from intake.pipeline import share_row
    held = store.get("settings", "intake.shares")
    rows = [share_row(conversation, at) for conversation, times in ((held or {}).get("value") or {}).items() for at in times]
    store.insert_absent("intake_shares", rows)
    if held:
        store.delete("settings", {"key": "intake.shares"})
    return len(rows)
