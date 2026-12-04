FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Build tools and headers are needed for RPi.GPIO, spidev, and Pillow.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        pkg-config \
        libjpeg62-turbo-dev \
        libfreetype-dev \
        zlib1g-dev \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install ".[pi]"

CMD ["deepseek-peak-hours"]
