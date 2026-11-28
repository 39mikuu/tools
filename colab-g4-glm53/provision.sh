#!/usr/bin/env bash
# Executed as an unprivileged runtime user, not on the local machine.
set -euo pipefail
umask 077
export PATH="/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin"
WORK="$1"
TIER="$2"
CTX="$3"
REV="$4"
MAYA_COMMIT=05cb382670ff8cd2f8eb122aecb9b4caaa89d9f0
case "$TIER" in
  2.51|4.05) SPEC=0.95 ;;
  3.05) SPEC=0.90 ;;
  *) exit 2 ;;
esac
case "$CTX" in 131072|262144) ;; *) exit 2 ;; esac
[[ "$REV" =~ ^[0-9a-f]{40}$ ]] || exit 2
cd "$WORK"
# No automatic apt upgrades or unpinned pip installs. The base image is trusted separately.
for tool in git cmake ninja nvcc; do command -v "$tool" >/dev/null; done
if [ -f "$WORK/requirements.lock" ]; then
  python3 -m venv "$WORK/venv"
else
  python3 -m venv --system-site-packages "$WORK/venv"
fi
PY="$WORK/venv/bin/python"
if [ -f "$WORK/requirements.lock" ]; then
  "$PY" -m pip --isolated install --require-hashes --only-binary=:all: -r "$WORK/requirements.lock"
fi
"$PY" -c 'import huggingface_hub, jinja2, regex, yaml, tqdm, requests, PIL, psutil, jsonschema, numpy'
git init "$WORK/maya"
git -C "$WORK/maya" remote add origin https://github.com/mw00/project-maya.git
git -C "$WORK/maya" fetch --depth 1 origin "$MAYA_COMMIT"
git -C "$WORK/maya" checkout --detach FETCH_HEAD
test "$(git -C "$WORK/maya" rev-parse HEAD)" = "$MAYA_COMMIT"
cd "$WORK/maya"
"$PY" -c 'import setup as S; S.get_llama_cpp()'
cmake -G Ninja -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DSTRATA_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120 \
  -DSTRATA_NATIVE_EXPERTS=ON -DSTRATA_BUILD_TESTS=OFF \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc \
  -DCUDAToolkit_ROOT=/usr/local/cuda \
  -DSTRATA_GGML_DIR="$WORK/maya/third_party/llama.cpp"
cmake --build build --target maya -j 24
"$PY" - "$WORK" "$TIER" "$REV" <<'PYCODE'
import sys
from pathlib import Path
from huggingface_hub import snapshot_download, hf_hub_download
work, tier, rev = sys.argv[1:]
snapshot_download(repo_id=f"MikeRoz/GLM-5.3-Flash-Uncensored-{tier}bpw-h6-exl3",
                  revision=rev, local_dir=work + "/model", token=False,
                  allow_patterns=["*.safetensors", "*.json", "*.jinja", "*.txt", "*.model", "*.tiktoken"])
hf_hub_download(repo_id="Anbeeld/GLM-5.3-Flash-DFlash2-GGUF",
                filename="GLM-5.3-Flash-DFlash2-Q4_K_M.gguf",
                revision="f3569acb7f9cee95e66d24442d75536eb00ab842",
                local_dir=work + "/drafter", token=False)
PYCODE
"$PY" "$WORK/maya/tools/exl3_pack.py" --model "$WORK/model"
"$PY" - "$WORK" "$TIER" "$CTX" "$SPEC" <<'PYCODE'
import json, sys
from pathlib import Path
work, tier, ctx, spec = sys.argv[1:]
pack = work + "/model/pack"
args = ["--glm-pack", pack, "--max-context", ctx, "--vram-reserve-mib", "200",
        "--glm-ram-resident", "--dflash", work + "/drafter/GLM-5.3-Flash-DFlash2-Q4_K_M.gguf",
        "--spec-min-p", spec]
args += ["--kv", "k8v4"] if int(ctx) <= 131072 else ["--kv", "int8", "--kv-resident", "20480"]
cfg = {"exe": work + "/maya/build/maya", "pack": pack, "tokenizer": pack + "/tokenizer",
       "model": f"glm-5.3-flash-uncensored-{tier}bpw", "model_name": f"glm-5.3-flash-uncensored-{tier}bpw",
       "host": "127.0.0.1", "port": 8090, "max_context": int(ctx), "args": args,
       "web_ui": False, "model_management": False,
       "env": {"CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": "0",
               "MAYA_GLM_PCIE_SHARE": "0.00", "MAYA_GLM_CPU_LANE": "18",
               "MAYA_GLM_NGRAM_DRAFT": "1", "MAYA_GLM_DSA_GRAPHS": "1"}}
Path(work, "maya.json").write_text(json.dumps(cfg), encoding="utf-8")
PYCODE
