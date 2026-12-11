"""Development-only helpers. Mounted only when STEELX_DEV_TOOLS=true, which is refused in
staging/production. Lets testers sign in to demo admin/NBFC accounts without a phone."""
import pyotp
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import MfaFactor, MfaStatus, User
from app.security import decrypt

router = APIRouter(prefix="/api/v1/dev", tags=["dev"])


@router.get("/totp")
def dev_totp(email: str, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == email.strip().lower())).scalar()
    factor = user and db.execute(
        select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status == MfaStatus.active)
    ).scalar()
    if not factor:
        raise HTTPException(404, detail={"code": "not_found", "message": "No authenticator for that email."})
    return {"code": pyotp.TOTP(decrypt(factor.secret_encrypted)).now()}
