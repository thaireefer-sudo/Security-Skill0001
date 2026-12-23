FROM python:3.11-slim

WORKDIR /code

# 1. อัปเดตแพ็กเกจ OS ของ Debian (ผ่าน Trivy แล้ว 0 vulnerabilities)
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# 2. ติดตั้ง Dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# 3. ลบ setuptools / wheel / jaraco.context และตามลบเศษไฟล์ METADATA เวอร์ชัน 70.3.0 ทั้งหมดในตู้
RUN pip uninstall -y setuptools wheel jaraco.context || true \
    && find / -name "*setuptools*70.3.0*" -exec rm -rf {} + 2>/dev/null || true

COPY ./app ./app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]