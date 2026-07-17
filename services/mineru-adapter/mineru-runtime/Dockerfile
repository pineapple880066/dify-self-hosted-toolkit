FROM python:3.12-slim-bookworm

ARG MINERU_VERSION=3.4.4
ARG TORCH_VERSION=2.7.1
ARG TORCHVISION_VERSION=0.22.1

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        fontconfig \
        fonts-noto-cjk \
        fonts-noto-core \
        libgl1 \
        libglib2.0-0 \
        libgomp1 && \
    fc-cache -f && \
    rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir \
        --index-url https://download.pytorch.org/whl/cpu \
        "torch==${TORCH_VERSION}" "torchvision==${TORCHVISION_VERSION}" && \
    python -m pip install --no-cache-dir "mineru[pipeline]==${MINERU_VERSION}" && \
    python -m pip check

# MinerU 3.4.4 imports six from its bundled PaddleOCR compatibility layer but
# does not declare it as a pipeline dependency.
RUN python -m pip install --no-cache-dir "six==1.17.0" && \
    python -m pip check

RUN groupadd --gid 10001 mineru && \
    useradd --uid 10001 --gid mineru --create-home --shell /usr/sbin/nologin mineru && \
    install -d -o mineru -g mineru /data/output /home/mineru/.cache

USER mineru
WORKDIR /home/mineru
EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=8s --retries=10 --start-period=60s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).read()"]

CMD ["mineru-api", "--host", "0.0.0.0", "--port", "8000"]
