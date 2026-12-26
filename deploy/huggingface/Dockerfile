# Hugging Face Spaces runs the container on port 8000 when app_port is set in
# the Space README. Everything else is the repository's normal image.
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY web ./web
ENV PORT=8000
ENV EVAL_MODE=true
ENV DATABASE_PATH=/tmp/tomato.db
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
