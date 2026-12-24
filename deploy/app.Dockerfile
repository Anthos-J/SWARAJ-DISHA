FROM python:3.12-slim AS packages
WORKDIR /build
COPY backend/requirements.lock .
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.lock

FROM python:3.12-slim
RUN useradd --uid 10001 --no-create-home app && mkdir /atlas_versions && chown app /atlas_versions
WORKDIR /app
COPY --from=packages /venv /venv
COPY backend backend
COPY data data
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production ATLAS_VERSIONS_DIR=/atlas_versions
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --start-interval=2s CMD \
    ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=8)"]
# One process: request limits and the market schedule are kept in its memory. Its own access log is
# off because it would write supplier links in full. Only the web container can reach this port.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", \
     "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
