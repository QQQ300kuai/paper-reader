FROM python:3.12-alpine

WORKDIR /app
COPY serve.py ./

ENV PYTHONUNBUFFERED=1

EXPOSE 8765

CMD ["python", "-u", "serve.py", "--host", "0.0.0.0", "--port", "8765"]
