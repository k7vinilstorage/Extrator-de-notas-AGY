FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    # O agy fica em /usr/local/bin (build com AGY=sim) ou na home, baixado pelo instalar-agy.
    PATH=/opt/venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin:/home/app/.local/bin \
    # Só o instalar-agy (ou um build novo) troca a versão do agy.
    AGY_CLI_DISABLE_AUTO_UPDATE=1 \
    # Faxina do /tmp e dos restos do agy (veja faxina.py); fora do Docker fica desligada.
    EXTRATOR_FAXINA=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl tzdata \
    && rm -rf /var/lib/apt/lists/*

# O agy é proprietário do Google e não pode ser redistribuído. Por isso a imagem nasce SEM
# ele: AGY=sim (o do compose.yaml) é só para quem constrói e usa no próprio servidor. A
# imagem que vai para terceiros o baixa depois, no servidor deles, com `instalar-agy`.
ARG AGY=nao
COPY instalar-agy /usr/local/bin/instalar-agy
RUN if [ "$AGY" = "sim" ]; then instalar-agy /usr/local/bin; fi

COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# A home inteira é um volume: o login do agy (em ~/.gemini) sobrevive a rebuilds.
RUN useradd --create-home --uid 1000 app
USER app
VOLUME /home/app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/saude')"

# Um único processo: os lotes ficam em memória.
CMD ["uvicorn", "extrator_agy.api:app", "--host", "0.0.0.0", "--port", "8000"]
