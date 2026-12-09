#!/usr/bin/env python3
"""
ELO AI Backend — Model Download Script
Downloads and caches all required models:
  - Silero VAD (PyTorch Hub)
  - Moonshine STT (Hugging Face)
  - faster-whisper (CTranslate2 / Hugging Face)
  - Kokoro TTS (ONNX runtime or PyTorch KPipeline)

Run this once before starting the backend:
    python scripts/download_models.py
"""

from __future__ import annotations

import os
import sys
import time
import urllib.request

# Load environment variables from .env
from dotenv import load_dotenv

load_dotenv()

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Set Hugging Face token if present in environment or .env
HF_TOKEN = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
if HF_TOKEN:
    os.environ["HF_TOKEN"] = HF_TOKEN
    os.environ["HUGGING_FACE_HUB_TOKEN"] = HF_TOKEN


# Configure UTF-8 for Windows console if possible
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def section(title: str) -> None:
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}")


def success(msg: str) -> None:
    print(f"  [OK] {msg}")


def info(msg: str) -> None:
    print(f"  [INFO] {msg}")


def error(msg: str) -> None:
    print(f"  [ERR] {msg}", file=sys.stderr)


def _download_file(url: str, dest_path: str, description: str) -> None:
    """Download a file with chunked streaming and percentage display."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    temp_path = dest_path + ".tmp"
    req = urllib.request.Request(url, headers={"User-Agent": "ELO-AI-Backend/1.0"})

    print(f"  Downloading {description}...")
    with urllib.request.urlopen(req) as resp, open(temp_path, "wb") as out_f:
        total = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        while True:
            chunk = resp.read(1024 * 1024)  # 1 MB chunk
            if not chunk:
                break
            out_f.write(chunk)
            downloaded += len(chunk)
            if total > 0:
                pct = min(100, downloaded * 100 // total)
                mb_done = downloaded / (1024 * 1024)
                mb_total = total / (1024 * 1024)
                print(f"\r  Downloading {description}: {pct}% ({mb_done:.1f}/{mb_total:.1f} MB)", end="", flush=True)
    print()

    if os.path.exists(dest_path):
        os.remove(dest_path)
    os.rename(temp_path, dest_path)


def download_silero_vad() -> bool:
    section("Silero VAD")
    try:
        import torch
        print("  Loading Silero VAD via PyTorch Hub...")
        t0 = time.monotonic()
        model, utils = torch.hub.load(
            repo_or_dir="snakers4/silero-vad",
            model="silero_vad",
            force_reload=False,
            trust_repo=True,
        )
        elapsed = time.monotonic() - t0
        success(f"Silero VAD loaded in {elapsed:.1f}s")
        return True
    except Exception as exc:
        error(f"Silero VAD failed: {exc}")
        return False


def download_moonshine() -> bool:
    section("Moonshine STT (Primary)")
    try:
        from app.config import get_settings
        settings = get_settings()
        model_id = settings.MOONSHINE_MODEL
        print(f"  Downloading {model_id} via HuggingFace Transformers...")

        from transformers import pipeline
        t0 = time.monotonic()
        pipe = pipeline(
            "automatic-speech-recognition",
            model=model_id,
            token=HF_TOKEN or None,
        )
        elapsed = time.monotonic() - t0
        success(f"Moonshine ({model_id}) loaded in {elapsed:.1f}s")
        del pipe
        return True
    except Exception as exc:
        error(f"Moonshine failed: {exc}")
        return False


def download_whisper() -> bool:
    section("faster-whisper (Fallback STT)")
    try:
        from app.config import get_settings
        settings = get_settings()
        model_size = settings.WHISPER_MODEL
        print(f"  Downloading {model_size} via faster-whisper...")

        from faster_whisper import WhisperModel
        t0 = time.monotonic()
        model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=None,
        )
        elapsed = time.monotonic() - t0
        success(f"faster-whisper ({model_size}) loaded in {elapsed:.1f}s")
        del model
        return True
    except Exception as exc:
        error(f"faster-whisper failed: {exc}")
        return False


def download_kokoro() -> bool:
    section("Kokoro TTS")
    from app.config import get_settings
    settings = get_settings()

    # 1. First, check/load kokoro-onnx (preferred for Python 3.10-3.14+, self-contained)
    try:
        import kokoro_onnx  # noqa: F401
        model_path = getattr(settings, "KOKORO_MODEL_PATH", "models/kokoro/kokoro-v1.0.onnx")
        voices_path = getattr(settings, "KOKORO_VOICES_PATH", "models/kokoro/voices-v1.0.bin")

        # Download ONNX model file if missing
        if not os.path.exists(model_path):
            onnx_url = (
                "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
                "model-files-v1.0/kokoro-v1.0.onnx"
            )
            _download_file(onnx_url, model_path, "Kokoro ONNX model (kokoro-v1.0.onnx)")

        # Download voices file if missing
        if not os.path.exists(voices_path):
            voices_url = (
                "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
                "model-files-v1.0/voices-v1.0.bin"
            )
            _download_file(voices_url, voices_path, "Kokoro voices data (voices-v1.0.bin)")

        # Verify by loading and doing a quick test inference
        t0 = time.monotonic()
        onnx_model = kokoro_onnx.Kokoro(model_path=model_path, voices_path=voices_path)
        samples, sr = onnx_model.create("Ready", voice=settings.KOKORO_VOICE)
        elapsed = time.monotonic() - t0
        success(f"Kokoro TTS (ONNX) loaded & verified in {elapsed:.1f}s (voice={settings.KOKORO_VOICE})")
        return True

    except Exception as onnx_err:
        info(f"Kokoro ONNX not active ({onnx_err}), checking PyTorch KPipeline...")

    # 2. Fall back to PyTorch KPipeline
    try:
        from kokoro import KPipeline
        t0 = time.monotonic()
        pipe = KPipeline(lang_code=settings.KOKORO_LANG_CODE)
        elapsed = time.monotonic() - t0
        success(f"Kokoro TTS (PyTorch KPipeline) loaded in {elapsed:.1f}s")
        del pipe
        return True
    except ImportError:
        error(
            "Kokoro TTS is not installed. To fix:\n"
            "   pip install kokoro-onnx soundfile espeakng-loader\n"
            "   or: pip install kokoro soundfile (and install espeak-ng at OS level)"
        )
        return False
    except Exception as exc:
        error(f"Kokoro TTS failed: {exc}")
        return False


def main() -> None:
    print("\nELO AI Backend — Model Download Script")
    print("This will download and cache all required models.")
    print("Ensure you have sufficient disk space (approx 2–4 GB total).\n")

    # HF Token Status
    if HF_TOKEN:
        masked = f"{HF_TOKEN[:4]}...{HF_TOKEN[-4:]}" if len(HF_TOKEN) > 8 else "***"
        info(f"HF_TOKEN detected ({masked}) — authenticated HuggingFace downloads active.")
    else:
        info("No HF_TOKEN detected. Requests to HuggingFace Hub will be unauthenticated.")
        info("Tip: You can add HF_TOKEN=hf_... to your .env file to eliminate rate limits.")
        info("     Get a free read token at: https://huggingface.co/settings/tokens")

    results = {
        "Silero VAD": download_silero_vad(),
        "Moonshine STT": download_moonshine(),
        "faster-whisper": download_whisper(),
        "Kokoro TTS": download_kokoro(),
    }

    section("Summary")
    all_ok = True
    for name, ok in results.items():
        status = "[OK] " if ok else "[ERR]"
        print(f"  {status} {name}")
        if not ok:
            all_ok = False

    if all_ok:
        print("\n[SUCCESS] All models ready. You can now start the backend:")
        print("   python run.py")
    else:
        print("\n[WARNING] Some models failed to download. Check the errors above.")
        sys.exit(1)


if __name__ == "__main__":
    main()
