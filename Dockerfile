FROM python:3.12-slim
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends fonts-khmeros tesseract-ocr tesseract-ocr-eng tesseract-ocr-khm && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
