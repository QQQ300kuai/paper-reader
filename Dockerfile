FROM python:3.12-alpine

WORKDIR /app
COPY serve.py ./

EXPOSE 8765

CMD ["python", "serve.py", "--host", "0.0.0.0", "--port", "8765"]
