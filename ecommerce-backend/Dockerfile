FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Test dependencies are included by default so `docker compose exec api pytest` works.
ARG INSTALL_DEV=true
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements.txt \
 && if [ "$INSTALL_DEV" = "true" ]; then pip install -r requirements-dev.txt; fi

RUN useradd --create-home --uid 1000 app
COPY --chown=app:app . .
RUN sed -i 's/\r$//' scripts/entrypoint.sh \
 && chmod +x scripts/entrypoint.sh \
 && mkdir -p data/generated \
 && chown -R app:app /app

USER app
EXPOSE 8000
ENTRYPOINT ["/app/scripts/entrypoint.sh"]
