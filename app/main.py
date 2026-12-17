import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import APIKeyHeader
from openai import OpenAI
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Integer, String, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.config import settings

# --- ระบบตรวจสอบ Admin API Key (OWASP ASVS V2 / V4) ---
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def verify_admin_key(api_key: str = Security(api_key_header)):
    if not settings.admin_api_key:
        raise HTTPException(
            status_code=500, detail="Admin API Key is not configured on the server"
        )
    if not api_key or not secrets.compare_digest(api_key, settings.admin_api_key):
        raise HTTPException(
            status_code=403, detail="Forbidden: Invalid or missing X-API-Key"
        )
    return api_key


engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


# --- โครงสร้างตาราง SQL ---
class PageViewLog(Base):
    __tablename__ = "page_view_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    page_path: Mapped[str] = mapped_column(String(255), index=True)
    device_type: Mapped[str] = mapped_column(String(50), default="web")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PaymentLog(Base):
    __tablename__ = "payment_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    txn_key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(String(100))
    amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(50), default="PAID")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Full Stack Analytics & Safe Payment API", lifespan=lifespan)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Schemas (OWASP ASVS V5.1) ---
class TrackRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=100)
    page_path: str = Field(..., min_length=1, max_length=255, pattern=r"^/.*")
    device_type: str = Field(default="mobile", pattern=r"^(mobile|desktop|tablet|web)$")


class PaymentRequest(BaseModel):
    txn_key: str = Field(..., min_length=4, max_length=100, pattern=r"^[A-Za-z0-9\-_]+$")
    user_id: str = Field(..., min_length=1, max_length=100)
    amount: int = Field(..., gt=0, le=10_000_000)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --- Routes ---
@app.get("/")
def serve_dashboard():
    return FileResponse("app/static/index.html")


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "env": settings.app_env, "database": "connected"}


@app.post("/api/track")
def track_page_view(payload: TrackRequest, db: Session = Depends(get_db)):
    log = PageViewLog(
        user_id=payload.user_id,
        page_path=payload.page_path,
        device_type=payload.device_type,
    )
    db.add(log)
    db.commit()
    return {"status": "recorded", "page_path": payload.page_path}


# จุดที่ 1: ล็อก /api/stats ด้วย X-API-Key
@app.get("/api/stats", dependencies=[Depends(verify_admin_key)])
def get_page_stats(db: Session = Depends(get_db)):
    stmt = (
        select(
            PageViewLog.page_path,
            func.count(PageViewLog.id).label("total_views"),
            func.count(func.distinct(PageViewLog.user_id)).label("unique_users"),
        )
        .group_by(PageViewLog.page_path)
        .order_by(func.count(PageViewLog.id).desc())
    )
    rows = db.execute(stmt).all()
    return [
        {
            "page_path": row.page_path,
            "total_views": row.total_views,
            "unique_users": row.unique_users,
        }
        for row in rows
    ]


@app.post("/api/pay")
def process_payment(payload: PaymentRequest, db: Session = Depends(get_db)):
    existing = db.execute(
        select(PaymentLog).where(PaymentLog.txn_key == payload.txn_key)
    ).scalar_one_or_none()

    if existing:
        return {
            "status": "duplicate_blocked",
            "message": "รายการนี้ชำระเงินไปแล้ว ระบบป้องกันการหักเงินซ้ำ",
            "txn_key": existing.txn_key,
        }

    try:
        payment = PaymentLog(
            txn_key=payload.txn_key,
            user_id=payload.user_id,
            amount=payload.amount,
            status="PAID",
        )
        db.add(payment)
        db.commit()
        return {
            "status": "success",
            "message": f"ชำระเงินสำเร็จ {payload.amount} บาท",
            "txn_key": payload.txn_key,
        }
    except IntegrityError:
        db.rollback()
        return {
            "status": "duplicate_blocked",
            "message": "ตรวจพบคำสั่งกดซ้ำพร้อมกัน ระบบบล็อกการหักเงินรอบที่เกินแล้ว",
            "txn_key": payload.txn_key,
        }


# จุดที่ 2: ล็อก /api/stats/ai-summary ด้วย X-API-Key
@app.get("/api/stats/ai-summary", dependencies=[Depends(verify_admin_key)])
def summarize_stats_with_ai(db: Session = Depends(get_db)):
    if not settings.llm_api_key or settings.llm_api_key.startswith("test-key"):
        raise HTTPException(
            status_code=400,
            detail="กรุณาใส่ LLM_API_KEY จริงในไฟล์ .env ก่อนเรียกใช้งานฟีเจอร์สรุปผล AI",
        )

    page_stmt = (
        select(
            PageViewLog.page_path,
            func.count(PageViewLog.id).label("total_views"),
            func.count(func.distinct(PageViewLog.user_id)).label("unique_users"),
        )
        .group_by(PageViewLog.page_path)
        .order_by(func.count(PageViewLog.id).desc())
    )
    page_rows = db.execute(page_stmt).all()

    pay_stmt = select(
        func.count(PaymentLog.id).label("total_orders"),
        func.coalesce(func.sum(PaymentLog.amount), 0).label("total_revenue"),
    ).where(PaymentLog.status == "PAID")
    pay_row = db.execute(pay_stmt).one()

    if not page_rows and pay_row.total_orders == 0:
        return {
            "raw_stats": {"pages": [], "payments": {"total_orders": 0, "total_revenue": 0}},
            "ai_summary": "ยังไม่มีข้อมูลสถิติการใช้งานหรือการชำระเงินในระบบ กรุณายิงข้อมูลทดสอบที่ /api/track หรือ /api/pay ก่อนครับ",
        }

    analytics_snapshot = {
        "page_traffic": [
            {
                "page": r.page_path,
                "total_views": r.total_views,
                "unique_users": r.unique_users,
            }
            for r in page_rows
        ],
        "payment_summary": {
            "successful_orders": pay_row.total_orders,
            "total_revenue_thb": pay_row.total_revenue,
        },
    }

    client = OpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        timeout=30.0,
    )

    system_prompt = (
        "คุณคือ Data Analyst ผู้เชี่ยวชาญด้าน Product Analytics และ E-Commerce "
        "หน้าที่ของคุณคือวิเคราะห์ข้อมูลสถิติ JSON ที่ได้รับ และสรุปเป็นภาษาไทยที่กระชับ อ่านง่าย "
        "ห้ามแต่งตัวเลขหรือคาดเดาข้อมูลที่ไม่มีอยู่ใน JSON โดยเด็ดขาด "
        "ให้จัดรูปแบบคำตอบเป็น 3 หัวข้อสั้นๆ ได้แก่: "
        "1. ภาพรวมทราฟฟิกและยอดขาย 2. หน้าที่มีประสิทธิภาพสูงสุด 3. ข้อเสนอแนะเชิงปฏิบัติ 1-2 ข้อ"
    )

    try:
        response = client.chat.completions.create(
            model=settings.llm_model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": f"ช่วยวิเคราะห์ข้อมูลสถิติล่าสุดชุดนี้:\n{json.dumps(analytics_snapshot, ensure_ascii=False)}",
                },
            ],
        )
        ai_text = response.choices[0].message.content
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"เชื่อมต่อ LLM API ไม่สำเร็จ: {str(e)}")

    return {
        "model_used": settings.llm_model,
        "raw_stats": analytics_snapshot,
        "ai_summary": ai_text,
    }