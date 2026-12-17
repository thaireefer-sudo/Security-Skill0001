import os
from concurrent.futures import ThreadPoolExecutor
os.environ["ADMIN_API_KEY"] = "ci-test-admin-key-1234"
# ใช้ SQLite ในหน่วยความจำสำหรับรัน Test บน GitHub โดยไม่ต้องต่อ Server จริง
os.environ["DATABASE_URL"] = "sqlite:///./test_ci.db"
os.environ["APP_ENV"] = "testing"

from fastapi.testclient import TestClient
from app.main import app, Base, engine

# สร้างตารางจำลองก่อนเริ่มทดสอบ
Base.metadata.create_all(bind=engine)
client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_prevent_double_payment_race_condition():
    payload = {
        "txn_key": "TEST-TXN-001",
        "user_id": "user_sec_test",
        "amount": 1000,
    }

    # จำลองการกดจ่ายเงินซ้ำพร้อมกัน 5 รอบด้วย txn_key เดียวกัน
    def send_pay():
        return client.post("/api/pay", json=payload).json()

    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(lambda _: send_pay(), range(5)))

    success_count = sum(1 for r in results if r["status"] == "success")
    blocked_count = sum(1 for r in results if r["status"] == "duplicate_blocked")

    # ต้องจ่ายสำเร็จแค่ 1 ครั้งเท่านั้น และอีก 4 ครั้งต้องถูกบล็อก
    assert success_count == 1
    assert blocked_count == 4


def test_analytics_tracking_and_stats():
    client.post("/api/track", json={"user_id": "u1", "page_path": "/promo", "device_type": "mobile"})
    client.post("/api/track", json={"user_id": "u1", "page_path": "/promo", "device_type": "mobile"})
    client.post("/api/track", json={"user_id": "u2", "page_path": "/promo", "device_type": "desktop"})

    stats = client.get(
    "/api/stats",
    headers={"X-API-Key": "ci-test-admin-key-1234"}
).json()
    promo = next(item for item in stats if item["page_path"] == "/promo")

    assert promo["total_views"] == 3
    assert promo["unique_users"] == 2
    
# ... (โค้ด test_health_endpoint, test_prevent_double_payment_race_condition, test_analytics_tracking_and_stats เดิม) ...


def test_asvs_v5_input_validation_rejects_malicious_payloads():
    # 1. ทดสอบส่งยอดเงินติดลบและยอดเป็น 0 (ต้องโดนบล็อกด้วย HTTP 422)
    res_negative = client.post("/api/pay", json={"txn_key": "TXN-NEG-01", "user_id": "u1", "amount": -500})
    res_zero = client.post("/api/pay", json={"txn_key": "TXN-ZERO-01", "user_id": "u1", "amount": 0})
    assert res_negative.status_code == 422
    assert res_zero.status_code == 422

    # 2. ทดสอบยิง SQL Injection / อักขระต้องห้ามใน txn_key
    res_sqli = client.post("/api/pay", json={"txn_key": "TXN' OR '1'='1", "user_id": "u1", "amount": 100})
    assert res_sqli.status_code == 422

    # 3. ทดสอบยิง URL แปลกปลอม (Open Redirect / XSS Path) ที่ไม่ได้ขึ้นต้นด้วย /
    res_bad_path = client.post("/api/track", json={"user_id": "u1", "page_path": "javascript:alert(1)", "device_type": "mobile"})
    assert res_bad_path.status_code == 422


def test_asvs_v14_security_headers_present():
    response = client.get("/health")
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"
    
def test_asvs_v4_admin_endpoints_require_valid_api_key():
    # ไม่ส่ง Key -> ต้องโดนบล็อก 403
    res_no_key = client.get("/api/stats")
    assert res_no_key.status_code == 403

    # ส่ง Key ผิด -> ต้องโดนบล็อก 403
    res_wrong_key = client.get("/api/stats", headers={"X-API-Key": "wrong-key"})
    assert res_wrong_key.status_code == 403

    res_ai_no_key = client.get("/api/stats/ai-summary")
    assert res_ai_no_key.status_code == 403

    # ส่ง Key ถูกต้อง -> ต้องเข้าได้ 200
    res_valid_key = client.get("/api/stats", headers={"X-API-Key": "ci-test-admin-key-1234"})
    assert res_valid_key.status_code == 200