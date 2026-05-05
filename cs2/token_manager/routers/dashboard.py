from datetime import datetime, timedelta
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func
from database import get_db
from models import Token, TokenLog

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    total = db.query(Token).count()
    active = db.query(Token).filter(Token.status == "active").count()
    dead = db.query(Token).filter(Token.status == "dead").count()
    cooldown = db.query(Token).filter(Token.status == "cooldown").count()
    disabled = db.query(Token).filter(Token.status == "disabled").count()

    since_24h = datetime.utcnow() - timedelta(hours=24)
    total_req = db.query(TokenLog).filter(TokenLog.created_at >= since_24h).count()
    success_req = db.query(TokenLog).filter(TokenLog.created_at >= since_24h, TokenLog.success == True).count()
    success_rate = round(success_req / total_req * 100, 1) if total_req > 0 else 0

    return {
        "total": total,
        "active": active,
        "dead": dead,
        "cooldown": cooldown,
        "disabled": disabled,
        "req_24h": total_req,
        "success_rate_24h": success_rate,
    }


@router.get("/chart/success-rate")
def success_rate_chart(db: Session = Depends(get_db)):
    """Hourly success rate for the last 24 hours."""
    now = datetime.utcnow()
    labels = []
    rates = []
    for i in range(23, -1, -1):
        hour_start = now - timedelta(hours=i + 1)
        hour_end = now - timedelta(hours=i)
        total = db.query(TokenLog).filter(
            TokenLog.created_at >= hour_start,
            TokenLog.created_at < hour_end
        ).count()
        success = db.query(TokenLog).filter(
            TokenLog.created_at >= hour_start,
            TokenLog.created_at < hour_end,
            TokenLog.success == True
        ).count()
        rate = round(success / total * 100, 1) if total > 0 else None
        labels.append(hour_end.strftime("%H:%M"))
        rates.append(rate)
    return {"labels": labels, "rates": rates}


@router.get("/chart/model-distribution")
def model_distribution(db: Session = Depends(get_db)):
    """Model call distribution in last 24h."""
    since_24h = datetime.utcnow() - timedelta(hours=24)
    rows = db.query(TokenLog.model, func.count(TokenLog.id)).filter(
        TokenLog.created_at >= since_24h,
        TokenLog.model != None
    ).group_by(TokenLog.model).all()
    return {"labels": [r[0] for r in rows], "values": [r[1] for r in rows]}


@router.get("/top-failures")
def top_failures(db: Session = Depends(get_db)):
    """Top 5 failing tokens."""
    tokens = db.query(Token).filter(Token.fail_count > 0).order_by(Token.fail_count.desc()).limit(5).all()
    return [
        {
            "display_token": t.display_token,
            "fail_count": t.fail_count,
            "status": t.status,
            "last_error": t.last_error,
        }
        for t in tokens
    ]
