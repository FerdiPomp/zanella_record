#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${ZANELLA_DATA_DIR:-$PROJECT_DIR/data}"
APP_USER="$(id -un)"
APP_GROUP="$(id -gn)"

cd "$PROJECT_DIR"
python3 -m venv --system-site-packages .venv
# Il wheel PyTorch Jetson 2.8.0 in uso richiede l'ABI NumPy 1.x per .numpy()/from_numpy().
.venv/bin/python -m pip install 'numpy==1.26.4'
if ! .venv/bin/python -c 'import pyzed.sl; import torch; import torchvision; import cv2; import numpy'; then
  echo "Prerequisiti mancanti o incompatibili: servono ZED SDK con pyzed, OpenCV e PyTorch/torchvision compatibili con JetPack e NumPy 1.26.4." >&2
  echo "Esegui: .venv/bin/python -m zanella_record diagnose --data-dir '$DATA_DIR'" >&2
  echo "Installa prima i pacchetti NVIDIA/Stereolabs per le versioni rilevate; poi rilancia questo script." >&2
  exit 1
fi

# Ultralytics risolve anche torch/torchvision: su Jetson devono restare i wheel
# compatibili con JetPack già verificati sopra.
CONSTRAINTS_FILE="$(mktemp)"
trap 'rm -f "$CONSTRAINTS_FILE"' EXIT
.venv/bin/python - "$CONSTRAINTS_FILE" <<'PY'
from importlib.metadata import version
from pathlib import Path
import sys

Path(sys.argv[1]).write_text("".join(
    f"{name}=={version(name)}\n" for name in ("torch", "torchvision", "numpy")
))
PY
.venv/bin/python -m pip install --constraint "$CONSTRAINTS_FILE" 'ultralytics>=8.3,<9'
.venv/bin/python -c 'import pyzed.sl, torch, torchvision, cv2, numpy, ultralytics'
.venv/bin/python - <<'PY'
import numpy as np
import torch
from torchvision.ops import nms

array = np.array([1.0], dtype=np.float32)
assert torch.from_numpy(array).numpy()[0] == 1.0, "Conversione NumPy/PyTorch non funzionante"
assert torch.cuda.is_available(), "PyTorch senza CUDA sulla ZED Box"
boxes = torch.tensor([[0, 0, 2, 2], [0, 0, 1, 1]], dtype=torch.float32, device="cuda")
scores = torch.tensor([1, 0.5], device="cuda")
assert nms(boxes, scores, 0.5).tolist() == [0, 1], "Torchvision NMS CUDA non funzionante"
print("NumPy, PyTorch e Torchvision CUDA verificati:", np.__version__, torch.__version__, torch.version.cuda)
PY
mkdir -p "$DATA_DIR/models"
if [ ! -f "$DATA_DIR/config.json" ]; then
  .venv/bin/python -m zanella_record apply-scene --data-dir "$DATA_DIR"
else
  echo "Configurazione esistente preservata. Per applicare la nuova ROI/4K15: .venv/bin/python -m zanella_record apply-scene --data-dir '$DATA_DIR'"
fi
export ZANELLA_DATA_DIR="$DATA_DIR"
.venv/bin/python - <<'PY'
import os
import shutil
from pathlib import Path
from ultralytics import YOLO

source = Path("yolo11n-pose.pt")
YOLO(str(source))
destination = Path(os.environ["ZANELLA_DATA_DIR"]) / "models" / source.name
shutil.copy2(source, destination)
print("Modello YOLO pronto:", destination)
PY
.venv/bin/python -m zanella_record diagnose --data-dir "$DATA_DIR"

UNIT_TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$UNIT_TMP_DIR"; rm -f "$CONSTRAINTS_FILE"' EXIT
cat > "$UNIT_TMP_DIR/zanella-record.service" <<EOF
[Unit]
Description=Zanella SVO2 recorder
After=network-online.target

[Service]
Type=simple
User=$APP_USER
Group=$APP_GROUP
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/.venv/bin/python -m zanella_record record --data-dir $DATA_DIR
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
cat > "$UNIT_TMP_DIR/zanella-web.service" <<EOF
[Unit]
Description=Zanella recorder web interface
After=network-online.target

[Service]
Type=simple
User=$APP_USER
Group=$APP_GROUP
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/.venv/bin/python -m zanella_record web --data-dir $DATA_DIR
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
sudo install -m 644 "$UNIT_TMP_DIR/zanella-record.service" /etc/systemd/system/zanella-record.service
sudo install -m 644 "$UNIT_TMP_DIR/zanella-web.service" /etc/systemd/system/zanella-web.service
sudo systemctl daemon-reload
sudo systemctl enable --now zanella-record.service zanella-web.service
sudo systemctl restart zanella-record.service zanella-web.service
echo "Servizi avviati. Apri http://<IP_ZED_BOX>:8080/ dalla rete privata."
