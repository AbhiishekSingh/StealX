"""/api/v1/me — who am I, and what can I do (drives the web/app menus)."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import audit

from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, current_principal
from app.routers.auth import user_summary

router = APIRouter(prefix="/api/v1", tags=["me"])


@router.get("/me")
def me(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return {
        "user": user_summary(db, p.user),
        "session": {
            "id": str(p.session.id),
            "channel": p.session.channel,
            "idle_expires_at": p.session.idle_expires_at.isoformat(),
            "absolute_expires_at": p.session.absolute_expires_at.isoformat(),
        },
    }


@router.get("/me/permissions")
def my_permissions(p: Principal = Depends(current_principal)):
    """UI hints only. The API enforces every permission on every request regardless."""
    return {
        "perm_version": p.user.perm_version,
        "permissions": [{"code": c, "scope": s.value} for c, s in sorted(p.perms.perms.items())],
    }


class PreferencesIn(BaseModel):
    theme: Literal["dark", "light", "system"]


@router.put("/me/preferences")
def set_preferences(body: PreferencesIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db),
                    ctx: ClientCtx = Depends(client_ctx)):
    """Personal appearance. Applies to this person on every device; it changes nobody else's view."""
    before = p.user.theme
    if before != body.theme:
        p.user.theme = body.theme
        audit.record(db, "preferences.update", actor_user_id=p.user.id, actor_org_id=p.user.org_id, entity_type="user",
                     entity_id=str(p.user.id), changes={"theme": [before, body.theme]}, ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
    return {"theme": p.user.theme}
