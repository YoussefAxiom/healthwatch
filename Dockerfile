FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY healthwatch ./healthwatch
COPY checks.example.json ./

RUN useradd --create-home --uid 10001 monitor && mkdir -p /data && chown -R monitor:monitor /app /data
USER monitor

EXPOSE 9090
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:9090/health')"

ENTRYPOINT ["python", "-m", "healthwatch.cli", "run"]
CMD ["--config", "checks.json", "--db", "/data/healthwatch.db"]
