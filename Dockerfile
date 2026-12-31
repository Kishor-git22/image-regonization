# The API and the matcher as one image (#533). How to run it: docs/container.md.
# It holds the code and its packages only. Settings and secrets come from the environment, and the
# model, the catalogue pictures and the keypoints from the folder mounted at /data.
# Images are pinned by digest; Dependabot updates the tag and the digest together.

FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv

FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/artlens
WORKDIR /src
# The packages first: they change less often than the code, so Docker can reuse this layer.
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/
COPY ai/pyproject.toml ai/
RUN uv sync --locked --no-dev --package artlens-api --no-install-workspace
COPY backend/artlens_api backend/artlens_api
COPY ai/artlens_ai ai/artlens_ai
RUN uv sync --locked --no-dev --package artlens-api --no-editable

FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
LABEL org.opencontainers.image.source="https://github.com/Kishor-git22/image-regonization" \
      org.opencontainers.image.description="ArtLens API and matcher"
# Security fixes Debian released after the base image was built. pip is not needed to run the API.
# CI passes today's date, so a reused copy of this layer is at most a day old.
ARG APT_DATE=unset
RUN echo "Debian updates of $APT_DATE" && apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y --root-user-action=ignore pip \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin artlens \
    && install -d -o artlens -g artlens /data
COPY --from=build /opt/artlens /opt/artlens
ENV PATH=/opt/artlens/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
USER 10001:10001
# Not /data: the API also reads a .env file from its working folder, and settings must come from outside.
WORKDIR /opt/artlens
EXPOSE 8001
# /status needs no key and answers 503 when Postgres, Qdrant or Valkey is down.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/status', timeout=8)"]
# Only the address in FORWARDED_ALLOW_IPS (default: this container itself) may say who the caller is.
CMD ["uvicorn", "artlens_api.main:app", "--host", "0.0.0.0", "--port", "8001", "--proxy-headers", "--no-server-header"]
