"""Admin 登录 — 用 username/password 换 api_token"""
import bcrypt
from datetime import datetime
from fastapi import APIRouter, Body, HTTPException
from sqlalchemy.orm import Session
from fastapi import Depends

from ..db import get_db
from ..models import AdminUser

router = APIRouter()


@router.post("/admin/login")
async def admin_login(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    username = (payload or {}).get("username", "").strip()
    password = (payload or {}).get("password", "")
    if not username or not password:
        raise HTTPException(400, "username and password required")

    u: AdminUser = db.query(AdminUser).filter(AdminUser.username == username).first()
    if not u:
        raise HTTPException(401, "invalid credentials")
    try:
        if not bcrypt.checkpw(password.encode(), u.password_hash.encode()):
            raise HTTPException(401, "invalid credentials")
    except ValueError:
        raise HTTPException(401, "invalid credentials")

    u.last_login_at = datetime.utcnow()
    db.commit()
    return {
        "username": u.username,
        "role": u.role,
        "api_token": u.api_token,
    }


@router.post("/admin/change-password")
async def admin_change_password(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    """老密码 + 新密码 改"""
    username = (payload or {}).get("username", "").strip()
    old_password = (payload or {}).get("old_password", "")
    new_password = (payload or {}).get("new_password", "")
    if not all([username, old_password, new_password]):
        raise HTTPException(400, "fields required")
    if len(new_password) < 8:
        raise HTTPException(400, "new password too short (min 8)")

    u: AdminUser = db.query(AdminUser).filter(AdminUser.username == username).first()
    if not u or not bcrypt.checkpw(old_password.encode(), u.password_hash.encode()):
        raise HTTPException(401, "invalid credentials")
    u.password_hash = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt()).decode()
    db.commit()
    return {"success": True}
