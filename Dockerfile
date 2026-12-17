FROM python:3.11-slim

WORKDIR /code

# 1. อัปเดตแพ็กเกจ OS ของ Debian (ผ่าน Trivy แล้ว 0 vulnerabilities)
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# 2. อัปเกรด pip, setuptools และแพ็กเกจระบบ Python เพื่อปิดช่องโหว่ทั้ง 3 รายการ (jaraco.context, setuptools, wheel)
RUN pip install --no-cache-dir --upgrade pip "setuptools>=78.1.1" "wheel>=0.46.2" "jaraco.context>=6.1.0"

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ./app ./app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]