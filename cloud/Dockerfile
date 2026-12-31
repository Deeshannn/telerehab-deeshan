# One Dockerfile for all three services. Choose with:  --build-arg SERVICE=auth|sync|clinical
FROM python:3.12-slim
ARG SERVICE
ENV SERVICE=$SERVICE PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common common
COPY migrations migrations
COPY manage.py .
COPY services/__init__.py services/__init__.py
COPY services/$SERVICE services/$SERVICE
RUN useradd --uid 10001 app
USER 10001
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn services.$SERVICE.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 20"]
