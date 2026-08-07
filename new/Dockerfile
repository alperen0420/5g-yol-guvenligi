# syntax=docker/dockerfile:1.7
FROM nvidia/cuda:12.1.0-base-ubuntu22.04

ARG DEBIAN_FRONTEND=noninteractive
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cu121
ARG HF_REPO=5g-guvenlik/5g-yol-guvenligi

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src \
    HOME=/app \
    XDG_CACHE_HOME=/app/.cache \
    YOLO_CONFIG_DIR=/tmp/ultralytics \
    HF_REPO=${HF_REPO} \
    LD_LIBRARY_PATH=/usr/local/lib/python3.11/dist-packages/nvidia/cuda_runtime/lib:/usr/local/lib/python3.11/dist-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/dist-packages/nvidia/cudnn/lib:/usr/local/lib/python3.11/dist-packages/nvidia/cufft/lib:/usr/local/lib/python3.11/dist-packages/nvidia/curand/lib:/usr/local/lib/python3.11/dist-packages/nvidia/cusolver/lib:/usr/local/lib/python3.11/dist-packages/nvidia/cusparse/lib:/usr/local/lib/python3.11/dist-packages/nvidia/nvtx/lib

WORKDIR /app

COPY third_party/GlobustVP ./third_party/GlobustVP
COPY requirements.txt ./

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    ffmpeg \
    git \
    libegl1 \
    libgl1 \
    libgles2 \
    libglib2.0-0 \
    libgomp1 \
    libsm6 \
    libxext6 \
    software-properties-common \
    build-essential \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update && apt-get install -y --no-install-recommends \
    python3.11 \
    python3.11-dev \
    python3.11-venv \
    && curl -sS https://bootstrap.pypa.io/get-pip.py | python3.11 \
    && ln -sf /usr/bin/python3.11 /usr/local/bin/python \
    && python -m pip install --upgrade pip setuptools wheel \
    && python -m pip install --index-url "${TORCH_INDEX_URL}" --extra-index-url https://pypi.org/simple torch==2.4.1+cu121 torchvision==0.19.1+cu121 \
    && python -m pip install -r requirements.txt \
    && python -m pip install --no-deps ultralytics==8.4.30 \
    && python -m pip install --no-deps mediapipe==0.10.33 \
    && python -m pip install --no-deps sixdrepnet==0.1.6 \
    && python -m pip install --no-deps onnxruntime-gpu==1.19.2 \
    && python -m pip install --no-deps onnx_paddleocr==0.2.4 \
    && find /usr/local/lib/python3.11/dist-packages/torch \
        /usr/local/lib/python3.11/dist-packages/onnxruntime \
        /usr/local/lib/python3.11/dist-packages/cv2 \
        -type f \( -name '*.so' -o -name '*.so.*' \) -exec strip --strip-unneeded {} + \
    && apt-get purge -y --auto-remove \
        build-essential \
        curl \
        dpkg-dev \
        g++ \
        g++-11 \
        gcc \
        gcc-11 \
        git \
        make \
        python3.11-dev \
        python3.11-venv \
        software-properties-common \
    && rm -rf /usr/local/lib/python3.11/dist-packages/polars* \
        /usr/local/lib/python3.11/dist-packages/_polars_runtime_32* \
        /usr/local/lib/python3.11/dist-packages/pymupdf* \
        /usr/local/lib/python3.11/dist-packages/fitz* \
        /usr/local/lib/python3.11/dist-packages/pdf2image* \
        /usr/local/lib/python3.11/dist-packages/toml* \
        /usr/local/lib/python3.11/dist-packages/typer* \
        /usr/local/lib/python3.11/dist-packages/rich* \
        /usr/local/lib/python3.11/dist-packages/pygments* \
        /usr/local/lib/python3.11/dist-packages/markdown_it* \
        /usr/local/lib/python3.11/dist-packages/mdurl* \
        /usr/local/lib/python3.11/dist-packages/shellingham* \
    && python -m pip install --force-reinstall "six>=1.16.0" \
    && rm -rf /usr/local/lib/python3.11/dist-packages/triton \
        /usr/local/lib/python3.11/dist-packages/triton-* \
        /usr/local/lib/python3.11/dist-packages/pip \
        /usr/local/lib/python3.11/dist-packages/pip-* \
        /usr/local/lib/python3.11/dist-packages/wheel \
        /usr/local/lib/python3.11/dist-packages/wheel-* \
        /usr/local/lib/python3.11/dist-packages/Cython \
        /usr/local/lib/python3.11/dist-packages/cython* \
        /usr/local/lib/python3.11/dist-packages/sklearn \
        /usr/local/lib/python3.11/dist-packages/scikit_learn* \
    && rm -rf /var/lib/apt/lists/* /tmp/* /root/.cache

COPY weights_manifest.json ./

ARG MODEL_CACHE_BUST=0
RUN --mount=type=secret,id=hf_token,required=false <<'SH'
set -eu
echo "model cache bust: ${MODEL_CACHE_BUST}" >/dev/null
mkdir -p /app/data/input /app/data/output /app/models /app/.cache/clip /tmp/ultralytics
chmod 777 /tmp/ultralytics
python - <<'PY'
from pathlib import Path
from huggingface_hub import snapshot_download
import os

token_path = Path("/run/secrets/hf_token")
token = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else None
snapshot_download(
    repo_id=os.environ["HF_REPO"],
    repo_type="model",
    local_dir="/app/models",
    allow_patterns=["weights/**"],
    token=token or None,
)
PY
rm -rf /app/.cache/huggingface
SH

COPY main.py ./
COPY configs ./configs
COPY src ./src
COPY scripts/manage-weights.py ./scripts/manage-weights.py

# Official command: python main.py
CMD ["python", "main.py"]
