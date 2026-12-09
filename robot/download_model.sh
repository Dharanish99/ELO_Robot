#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
MODEL_DIR="$ROOT/models"
ARCHIVE="$MODEL_DIR/coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip"
URL="https://storage.googleapis.com/download.tensorflow.org/models/tflite/coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip"
mkdir -p "$MODEL_DIR"
if [[ -f "$MODEL_DIR/detect.tflite" ]]; then
  echo "Model already present: $MODEL_DIR/detect.tflite"
  exit 0
fi
command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
echo "Downloading official SSD-MobileNet V1 quantized model..."
curl --fail --location --retry 3 --retry-delay 2 "$URL" -o "$ARCHIVE"
unzip -o "$ARCHIVE" -d "$MODEL_DIR" >/dev/null
if [[ ! -f "$MODEL_DIR/detect.tflite" ]]; then
  echo "ERROR: detect.tflite not found after extraction" >&2
  exit 1
fi
rm -f "$ARCHIVE"
echo "Model ready: $MODEL_DIR/detect.tflite"
