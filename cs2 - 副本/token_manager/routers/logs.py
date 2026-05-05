from typing import Optional
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from database import get_db
from models import TokenLog, AuditLog

router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("/audit")
def audit_logs(
    page: int = 1,
    page_size: int = 30,
    action: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(AuditLog)
    if action:
        query = query.filter(AuditLog.action == action)
    total = query.count()
    items = query.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "total": total,
        "items": [
            {
                "id": l.id,
                "operator": l.operator,
                "action": l.action,
                "target": l.target,
                "detail": l.detail,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in items
        ],
    }


@router.get("/requests")
def request_logs(
    page: int = 1,
    page_size: int = 30,
    model: Optional[str] = None,
    success: Optional[bool] = None,
    display_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(TokenLog)
    if model:
        query = query.filter(TokenLog.model == model)
    if success is not None:
        query = query.filter(TokenLog.success == success)
    if display_token:
        query = query.filter(TokenLog.display_token.contains(display_token))
    total = query.count()
    items = query.order_by(TokenLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "total": total,
        "items": [
            {
                "id": l.id,
                "display_token": l.display_token,
                "model": l.model,
                "status_code": l.status_code,
                "latency_ms": l.latency_ms,
                "success": l.success,
                "error_msg": l.error_msg,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in items
        ],
    }
