"""What the screens need to know about the product itself: names, states and lists that would otherwise be written twice."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.backend.auth import current_user
from app.backend.enterprise import _main
from board.findings import CLAIMS
from board.schema import CASE_STATES, DECISIONS, FIX_STATES, HOLD_REASONS, SUB_CAUSES, VERDICTS, active_sub_causes

router = APIRouter(prefix="/api")


@router.get("/meta")
def meta(user=Depends(current_user)):
    active = active_sub_causes(_main().STORE)
    return {"verdicts": list(VERDICTS), "sub_causes": [{"name": s, "active": s in active} for s in SUB_CAUSES], "claims": sorted(CLAIMS),
            "states": {"case": CASE_STATES, "fix": FIX_STATES}, "decisions": DECISIONS, "hold_reasons": HOLD_REASONS}
