FROM python:3.12-alpine

WORKDIR /app

ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir "psycopg[binary]>=3.0"

COPY serve.py ./
COPY db/ ./db/
COPY data/ ./data/
COPY static/ ./static/
COPY templates/ ./templates/

EXPOSE 8765

CMD ["python", "serve.py", "--host", "0.0.0.0", "--port", "8765"]
