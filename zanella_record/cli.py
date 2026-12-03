"""Comandi per diagnosi, registrazione e pagina web."""
from __future__ import annotations

import argparse
import importlib.metadata
import logging
import os
import platform
import shutil
import statistics
import subprocess
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import apply_scene, load


def diagnostic(root: Path):
    print(f"Python: {platform.python_version()}")
    print(f"Sistema: {platform.platform()}")
    for name in ("ultralytics", "torch", "torchvision", "numpy"):
        try:
            print(f"{name}: {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            print(f"{name}: non installato")
    try:
        import torch
        print(f"CUDA PyTorch: {'disponibile' if torch.cuda.is_available() else 'non disponibile'}")
        if torch.cuda.is_available():
            print(f"GPU PyTorch: {torch.cuda.get_device_name(0)}")
    except Exception as exc:
        print(f"CUDA PyTorch: non verificabile ({exc})")
    try:
        import cv2
        print(f"OpenCV: {cv2.__version__}")
    except Exception as exc:
        print(f"OpenCV: non disponibile ({exc})")
    for path in (Path("/etc/nv_tegra_release"), Path("/usr/local/zed/version.txt")):
        print(f"{path}: {path.read_text().strip() if path.exists() else 'non trovato'}")
    root.mkdir(parents=True, exist_ok=True)
    for command in (["dpkg-query", "-W", "nvidia-jetpack", "nvidia-l4t-core"],
                    ["nvpmodel", "-q"], ["df", "-h", str(root)], ["free", "-h"]):
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
            print(f"{' '.join(command)}: {(result.stdout or result.stderr).strip()[:300]}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"{' '.join(command)}: {exc}")
    try:
        import pyzed.sl as sl
        print(f"pyzed: disponibile; SDK {sl.Camera.get_sdk_version()}")
        print(f"CameraOne: {hasattr(sl, 'CameraOne')}")
        print(f"Modalità HD4K nello SDK: {hasattr(sl.RESOLUTION, 'HD4K')}")
        if hasattr(sl, "CameraOne"):
            try:
                print(f"ZED X One rilevate: {sl.CameraOne.get_device_list()}")
            except Exception as exc:
                print(f"Elenco camere non disponibile: {exc}")
    except Exception as exc:
        print(f"pyzed: non disponibile ({exc})")
    disk = shutil.disk_usage(root)
    print(f"Disco: {disk.free / 1024**3:.2f} GB liberi su {disk.total / 1024**3:.2f} GB")
    cfg = load(root / "config.json")
    print(f"Acquisizione configurata: {cfg['resolution']} @ {cfg['fps']} fps")
    print(f"ROI configurata: {cfg['roi']}")
    model = Path(cfg["pose_model"])
    if not model.is_absolute(): model = root / model
    print(f"Modello YOLO: {model} ({'presente' if model.exists() else 'MANCANTE'})")
    print(f"Directory dati: {root}")


def probe_camera(root: Path, seconds: int):
    """Registra due segmenti brevi e misura la continuità dei timestamp SDK."""
    from .camera import ZedOneCamera

    config = load(root / "config.json")
    if shutil.disk_usage(root).free < config["min_free_gb"] * 1024**3:
        raise SystemExit("Spazio libero sotto soglia: prova camera annullata")
    folder = root / "probes"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        camera = ZedOneCamera(config["fps"], config["resolution"])
    except Exception as exc:
        raise SystemExit(f"Apertura camera fallita: {exc}") from exc
    previous_stamp = None
    try:
        for number in (1, 2):
            path = folder / f"probe_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}_{number}.svo2"
            frames = 0
            gaps = []
            inter_segment_gap = None
            shape = None
            camera.start(path)
            started = time.monotonic()
            try:
                while time.monotonic() - started < seconds:
                    frame, stamp = camera.grab(image=shape is None)
                    if frame is not None:
                        shape = frame.shape
                    if previous_stamp is not None:
                        gap = (stamp - previous_stamp) / 1e6
                        if frames == 0:
                            inter_segment_gap = gap
                        else:
                            gaps.append(gap)
                    previous_stamp = stamp
                    frames += 1
            finally:
                elapsed = time.monotonic() - started
                camera.stop()
            print(f"Segmento {number}: {path}")
            print(f"  frame={frames}, durata={elapsed:.2f}s, fps_effettivi={frames/elapsed:.2f}, anteprima={shape}, SVO={config['resolution']}")
            gap_limit = max(70, 1_600 / config["fps"])
            print(f"  dimensione={path.stat().st_size / 1024**2:.1f} MiB, gap_primi_frame={gaps[0] if gaps else 0:.1f} ms, gap_massimo_interno={max(gaps, default=0):.1f} ms, gap_interni_oltre_{gap_limit:.0f}ms={sum(g<=0 or g>gap_limit for g in gaps)}")
            if inter_segment_gap is not None:
                print(f"  gap_fra_segmenti={inter_segment_gap:.1f} ms")
        print("Controlla la riproducibilità dei due SVO2 prima dell'uso operativo.")
    finally:
        camera.close()


def inspect_probes(root: Path):
    """Legge i due SVO2 più recenti per verificare frame e timestamp salvati."""
    import pyzed.sl as sl

    paths = sorted((root / "probes").glob("*.svo2"))[-2:]
    if len(paths) != 2:
        raise SystemExit("Servono almeno due SVO2 in data/probes")
    previous_last = None
    for path in paths:
        source = sl.InputType()
        source.set_from_svo_file(str(path))
        init = sl.InitParametersOne()
        init.input = source
        init.svo_real_time_mode = False
        camera = sl.CameraOne()
        result = camera.open(init)
        if result != sl.ERROR_CODE.SUCCESS:
            raise SystemExit(f"Apertura SVO2 fallita ({path}): {result}")
        try:
            declared = camera.get_svo_number_of_frames()
            stamps = []
            while True:
                result = camera.grab()
                if result == sl.ERROR_CODE.END_OF_SVOFILE_REACHED:
                    break
                if result != sl.ERROR_CODE.SUCCESS:
                    raise RuntimeError(f"Lettura SVO2 fallita ({path}): {result}")
                stamps.append(int(camera.get_timestamp(sl.TIME_REFERENCE.IMAGE).get_nanoseconds()))
            if len(stamps) < 2:
                raise RuntimeError(f"SVO2 con meno di due frame: {path}")
            deltas = [b - a for a, b in zip(stamps, stamps[1:])]
            valid_deltas = [delta for delta in deltas if delta > 0]
            if not valid_deltas:
                raise RuntimeError(f"Timestamp SVO2 non validi: {path}")
            period_ns = statistics.median(valid_deltas)
            limit = max(70, 1.6 * period_ns / 1e6)
            bad_gaps = [(i, round(delta / 1e6, 1)) for i, delta in enumerate(deltas, 1)
                        if delta <= 0 or delta / 1e6 > limit]
            first, last = stamps[0], stamps[-1]
            print(f"{path}: frame_letti={len(stamps)}, frame_dichiarati={declared}, fps_da_timestamp={1e9 / period_ns:.2f}, primo_ns={first}, ultimo_ns={last}")
            print(f"  gap_interni_oltre_{limit:.0f}ms={bad_gaps[:10]}{'...' if len(bad_gaps) > 10 else ''}")
            if previous_last is not None:
                print(f"  gap_fra_file={(first - previous_last) / 1e6:.1f} ms")
            previous_last = last
        finally:
            camera.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Registrazione ZED X One")
    parser.add_argument("command", choices=["diagnose", "probe-camera", "inspect-probes", "apply-scene", "record", "web"])
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("ZANELLA_DATA_DIR", "./data")))
    parser.add_argument("--seconds", type=int, default=10, help="secondi per segmento nella prova camera")
    args = parser.parse_args(argv)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler()]
    if args.command not in ("diagnose", "apply-scene", "probe-camera", "inspect-probes"):
        handlers.append(RotatingFileHandler(args.data_dir / f"{args.command}.log", maxBytes=5_000_000, backupCount=3))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    if args.command == "diagnose":
        diagnostic(args.data_dir)
    elif args.command == "apply-scene":
        config = apply_scene(args.data_dir / "config.json")
        print(f"Scena applicata: {config['resolution']} @ {config['fps']} fps; ROI con {len(config['roi'])} punti")
    elif args.command == "probe-camera":
        if not 3 <= args.seconds <= 60:
            parser.error("--seconds deve essere tra 3 e 60")
        probe_camera(args.data_dir, args.seconds)
    elif args.command == "inspect-probes":
        inspect_probes(args.data_dir)
    elif args.command == "record":
        from .recorder import Recorder
        Recorder(args.data_dir).run()
    else:
        from .web import serve
        cfg = load(args.data_dir / "config.json")
        serve(args.data_dir, cfg["web_host"], cfg["web_port"])


if __name__ == "__main__":
    main()
