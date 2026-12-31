"""Cases reopened before `cases.reopened_at` existed get it from the log. Without it a case would go on working with
the fixes that did not hold."""


def run(store) -> int:
    n = 0
    for c in store.select("cases", {"reopened": (">", 0), "reopened_at": None}, columns=["case_id"]):
        last = store.select("activity_log", {"action": "case.reopened", "subject": c["case_id"]}, columns=["time"], order="time desc", limit=1)
        if last:
            store.update("cases", {"case_id": c["case_id"], "reopened_at": None}, {"reopened_at": last[0]["time"]})
            n += 1
    return n
