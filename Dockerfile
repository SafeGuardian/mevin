FROM python:3.12-slim
ARG EXTRAS=recommended
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md ./
COPY mevin ./mevin
RUN pip install --no-cache-dir ".[${EXTRAS}]" && rm -rf /src
ENV MEVIN_DATA=/data MEVIN_HOST=0.0.0.0 MEVIN_ENV_FILE=/data/mevin.env
VOLUME /data
EXPOSE 8031
CMD ["mevin", "serve"]
