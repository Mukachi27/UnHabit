FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY docs ./docs

RUN mkdir -p /app/data && chmod 777 /app/data

EXPOSE 7860 8766

CMD ["python3", "-m", "src.main"]
