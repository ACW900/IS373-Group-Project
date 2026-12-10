# Coverage (AI job finder): standard-library Python only, so there is no dependency stage.
# Base image and non-root pattern reused from Dylan's rag-glass-box image.
FROM python:3.13.15-slim-trixie@sha256:7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b

RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip setuptools \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /data && chown 10001:10001 /data

WORKDIR /app
COPY app.py fetch.py harness.py posting_store.py postings.py report.py skills.py summary.py ./
COPY glassbox ./glassbox
COPY static ./static
COPY data/sources ./data/sources
COPY data/skills.json data/boards.json ./data/
COPY data/fixtures ./data/fixtures

ARG COMMIT_SHA=local
ARG BUILT_AT=unavailable
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 PORT=8000 \
    COVERAGE_DB=/data/coverage.db \
    COMMIT_SHA=$COMMIT_SHA BUILT_AT=$BUILT_AT
LABEL org.opencontainers.image.source="https://github.com/ACW900/IS373-Group-Project" \
      org.opencontainers.image.description="IS373 group project: Coverage, an AI job finder" \
      org.opencontainers.image.revision="$COMMIT_SHA" \
      org.opencontainers.image.created="$BUILT_AT"

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=6 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["python", "app.py"]
