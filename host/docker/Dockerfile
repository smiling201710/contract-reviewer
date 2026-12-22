# Gateway của máy chủ suy luận (FastAPI + uvicorn). Build từ gốc repo:
#   docker compose -f host/docker/compose.yaml build
# Image gốc ghim theo digest (python:3.12-slim, Docker Official Image, kiểm ngày 20/12/2026).
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# Thư viện bên thứ ba: đúng phiên bản và hash trong uv.lock (uv export), pip từ chối gói lệch hash
COPY host/docker/requirements.txt /app/requirements.txt
RUN pip install --require-hashes -r /app/requirements.txt

# Mã của dự án (thuần Python, không cần build)
COPY shared/src /app/shared
COPY host/src /app/host
ENV PYTHONPATH=/app/shared:/app/host

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin gateway
USER 10001
EXPOSE 8443
ENTRYPOINT ["python", "-m", "cr_host"]
