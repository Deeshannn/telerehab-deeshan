FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
# Do not run as root inside the container.
RUN useradd --uid 10001 fog
USER 10001
EXPOSE 8443
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8443", \
     "--ssl-keyfile", "/certs/fog.key", "--ssl-certfile", "/certs/fog.crt"]
