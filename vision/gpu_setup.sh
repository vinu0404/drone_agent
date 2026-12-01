#!/usr/bin/env bash
# One-time setup on the GPU host (Lightning AI Studio with an L4, or Colab).
# Installs the vision stack into its own venv and starts vLLM serving Qwen3-VL-4B on :8001.
set -euo pipefail
cd "$(dirname "$0")/.."

# Studio storage persists across stop/start, so install only once.
if [[ ! -f .venv-gpu/.installed ]]; then
  # uv: fast installs and doesn't need the OS python3-venv package (missing on Lightning images)
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  # uv-managed Python ships headers (Python.h) that Triton needs to compile kernels; the OS python lacks them
  uv venv .venv-gpu --python 3.12 --python-preference only-managed
  source .venv-gpu/bin/activate
  uv pip install -r vision/requirements-gpu.txt
  uv pip freeze > vision/requirements-gpu.lock   # pin what actually got installed
  touch .venv-gpu/.installed
else
  source .venv-gpu/bin/activate
  echo "Packages already installed; skipping."
fi
# Fetch every model once up front (all land in persistent storage): RF-DETR-M weights, SigLIP2, Qwen3-VL-4B.
if [[ ! -f .venv-gpu/.models ]]; then
  python - <<'PY'
from huggingface_hub import snapshot_download
from rfdetr import RFDETRMedium
RFDETRMedium()                                   # downloads rf-detr-medium weights
snapshot_download("google/siglip2-base-patch16-224")
snapshot_download("Qwen/Qwen3-VL-4B-Instruct")
print("models cached")
PY
  touch .venv-gpu/.models
fi
# Model weights are cached in ~/.cache/huggingface (persistent), so later starts don't re-download.
curl -sf http://localhost:8001/v1/models >/dev/null && { echo "vLLM already running"; exit 0; }

nvidia-smi --query-gpu=name,memory.total --format=csv

# 4B in bf16 fits an L4 (24 GB); cap context and memory so the detector/SigLIP share the card.
nohup vllm serve Qwen/Qwen3-VL-4B-Instruct --port 8001 \
  --max-model-len 8192 --gpu-memory-utilization 0.60 --limit-mm-per-prompt '{"image":1}' \
  > vllm.log 2>&1 &
echo "vLLM starting (log: vllm.log). Waiting for it to answer..."
for _ in $(seq 1 120); do
  curl -sf http://localhost:8001/v1/models >/dev/null && { echo "vLLM ready"; exit 0; }
  sleep 5
done
echo "vLLM did not start in 10 min; check vllm.log" >&2; exit 1
