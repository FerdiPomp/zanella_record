"""Configurazione condivisa tra registratore e pagina web."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULTS = {
    "timezone": "Europe/Rome",
    "schedule_start": "06:30",
    "schedule_end": "18:30",
    # ROI iniziale ricavata da view_oven_1.png (3840x2160): forno, pressa
    # e passaggio dell'operatore anche a destra. Da calibrare sul ciclo reale.
    "roi": [[0.05, 0.35], [0.30, 0.30], [0.53, 0.30], [0.57, 0.55],
            [0.94, 0.55], [0.94, 0.97], [0.07, 0.98], [0.03, 0.68]],
    "resolution": "HD4K",
    "fps": 15,
    "segment_seconds": 120,
    "pre_seconds": 120,
    "post_seconds": 180,
    "analysis_fps": 4,
    "motion_threshold": 0.003,
    "motion_pixels": 18,
    "pose_model": "models/yolo11n-pose.pt",
    "pose_confidence": 0.25,
    "min_free_gb": 5,
    "web_host": "0.0.0.0",
    "web_port": 8080,
}


def validate(data: dict) -> dict:
    if not isinstance(data, dict) or set(data) - set(DEFAULTS):
        raise ValueError("Chiavi di configurazione non valide")
    result = DEFAULTS | data
    if result["resolution"] not in ("HD4K", "HD1200", "HD1080", "AUTO"):
        raise ValueError("resolution: usare HD4K, HD1200, HD1080 o AUTO")
    if result["resolution"] == "HD4K" and result["fps"] != 15:
        raise ValueError("ZED X One 4K: HD4K supporta 15 fps")
    ZoneInfo(result["timezone"])
    for key in ("schedule_start", "schedule_end"):
        time.fromisoformat(result[key])
    for key, lo, hi in (("fps", 1, 60), ("segment_seconds", 30, 3600),
                        ("pre_seconds", 0, 3600), ("post_seconds", 0, 7200),
                        ("analysis_fps", 0.2, 15), ("motion_threshold", 0.001, 0.5),
                        ("motion_pixels", 1, 255), ("pose_confidence", 0.01, 0.99),
                        ("min_free_gb", 0.1, 1000), ("web_port", 1, 65535)):
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
            raise ValueError(f"{key}: valore fuori intervallo {lo}–{hi}")
    roi = result["roi"]
    if roi is not None:
        if not isinstance(roi, list) or len(roi) < 3 or len(roi) > 30:
            raise ValueError("ROI: servono 3–30 punti")
        for p in roi:
            if not isinstance(p, list) or len(p) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (float, int)) or not 0 <= v <= 1 for v in p
            ):
                raise ValueError("ROI: coordinate normalizzate tra 0 e 1")
    if not isinstance(result["pose_model"], str) or not result["pose_model"]:
        raise ValueError("pose_model non valido")
    if not isinstance(result["web_host"], str):
        raise ValueError("web_host non valido")
    return result


def load(path: Path) -> dict:
    if not path.exists():
        return validate({})
    stored = json.loads(path.read_text())
    if "resolution" not in stored:
        stored["resolution"] = "AUTO"  # vecchie configurazioni usavano AUTO
    return validate(stored)


def apply_scene(path: Path) -> dict:
    """Applica la scena delle due immagini, preservando orari e rete esistenti."""
    config = load(path)
    for key in ("roi", "resolution", "fps", "motion_threshold", "motion_pixels", "pose_confidence"):
        config[key] = DEFAULTS[key]
    return save(path, config)


def save(path: Path, data: dict) -> dict:
    config = validate(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(config, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return config


def in_schedule(config: dict, now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(config["timezone"])).time().replace(tzinfo=None)
    start = time.fromisoformat(config["schedule_start"])
    end = time.fromisoformat(config["schedule_end"])
    return start <= local < end if start < end else local >= start or local < end
