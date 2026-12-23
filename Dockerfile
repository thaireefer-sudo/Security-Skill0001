FROM python:3.11-slim

WORKDIR /code

# 1. อัปเดตแพ็กเกจ OS ของ Debian
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# 2. ติดตั้ง Dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# 3. ลบ setuptools, wheel, jaraco.context และลบไฟล์ bundled wheel ใน ensurepip ทั้งหมด
RUN pip uninstall -y setuptools wheel jaraco.context || true \
    && rm -rf /usr/local/lib/python3.11/ensurepip \
    && find / -iname "*setuptools*" -maxdepth 6 -exec rm -rf {} + 2>/dev/null || true

COPY ./app ./app

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]