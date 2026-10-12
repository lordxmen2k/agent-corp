FROM python:3.12-slim

WORKDIR /app

COPY agentkernel /app/agentkernel
COPY company-image /app

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app

EXPOSE 7000

CMD ["python", "-m", "app.main"]
