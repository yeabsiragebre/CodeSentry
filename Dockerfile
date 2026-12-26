FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CODESENTRY_V8_HOST=0.0.0.0 \
    CODESENTRY_DB_PATH=/var/lib/codesentry/CodeSentry.db

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-runtime.txt ./requirements-runtime.txt
RUN python -m pip install --no-cache-dir -r requirements-runtime.txt

COPY app ./app
COPY scripts/scan_commits_v6.py ./scripts/scan_commits_v6.py
COPY scripts/CodeSentry.py ./scripts/CodeSentry.py
COPY main.py ./main.py

RUN mkdir -p /var/lib/codesentry \
    && groupadd --system --gid 10001 codesentry \
    && useradd --system --uid 10001 --gid 10001 --no-create-home codesentry \
    && chown -R codesentry:codesentry /app /var/lib/codesentry

USER 10001:10001

EXPOSE 8766

ENTRYPOINT ["python", "main.py"]
CMD ["scan"]
