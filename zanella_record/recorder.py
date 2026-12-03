"""Ciclo di acquisizione. Un solo thread chiama CameraOne; YOLO lavora separatamente."""
from __future__ import annotations

import logging
import os
import shutil
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2

from .camera import ZedOneCamera
from .catalog import Catalog
from .config import in_schedule, load
from .detector import MotionDetector, PoseWorker

LOG = logging.getLogger(__name__)


class Recorder:
    def __init__(self, root: Path, camera_factory=ZedOneCamera, pose_factory=PoseWorker):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.catalog = Catalog(self.root)
        self.catalog.recover()
        self.catalog.recover_promotions()
        self.catalog.recover_deletions()
        self.config_path = self.root / "config.json"
        self.config = load(self.config_path)
        self.camera_factory = camera_factory
        self.pose_factory = pose_factory
        self.camera = None
        self.pose = None
        self.motion = MotionDetector(self.config["motion_threshold"], self.config["motion_pixels"])
        self.segment_id = None
        self.segment_start = 0.0
        self.last_frame_ns = None
        self.last_gap = 0.0
        self.next_analysis = 0.0
        self.next_config = 0.0
        self.next_status = 0.0
        self.next_disk = 0.0
        self.disk_ok = True
        self.last_activity = 0.0
        self.last_observed_activity = 0.0
        self.stop_requested = False
        self.started_fps = None
        self.started_resolution = None
        self.catalog.status("state", "avvio")
        self.catalog.status("frame_gap", "")

    def request_stop(self, *_):
        self.stop_requested = True

    def _status(self, state: str, error: str = ""):
        if self.catalog.statuses().get("state") != state or error:
            LOG.info("Stato: %s %s", state, error)
        self.catalog.status("state", state)
        self.catalog.status("error", error)
        self.catalog.status("updated", datetime.now(timezone.utc).isoformat())

    def _reload_config(self):
        try:
            new = load(self.config_path)
            if self.camera and (new["fps"] != self.started_fps or new["resolution"] != self.started_resolution):
                self.catalog.status("configuration_note", "FPS/risoluzione nuovi applicati alla prossima apertura della camera")
            if (new["motion_threshold"], new["motion_pixels"]) != (self.config["motion_threshold"], self.config["motion_pixels"]):
                self.motion = MotionDetector(new["motion_threshold"], new["motion_pixels"])
            if self.pose and (new["pose_model"], new["pose_confidence"]) != (self.config["pose_model"], self.config["pose_confidence"]):
                self.catalog.status("configuration_note", "Modello YOLO nuovo applicato al riavvio del servizio")
            self.config = new
        except Exception as exc:
            self.catalog.status("configuration_note", f"Configurazione non valida: {exc}")

    def _free_bytes(self):
        return shutil.disk_usage(self.root).free

    def _disk_ok(self):
        free = self._free_bytes()
        self.catalog.status("free_bytes", str(free))
        return free >= self.config["min_free_gb"] * 1024**3

    def _open_camera(self):
        self.camera = self.camera_factory(self.config["fps"], self.config["resolution"])
        self.started_fps = self.config["fps"]
        self.started_resolution = self.config["resolution"]
        model_path = Path(self.config["pose_model"])
        if not model_path.is_absolute():
            model_path = self.root / model_path
        self.pose = self.pose_factory(model_path, self.config["pose_confidence"])
        self.motion = MotionDetector(self.config["motion_threshold"], self.config["motion_pixels"])
        self.last_frame_ns = None
        self.catalog.status("camera", "connessa")

    def _begin_segment(self):
        ident, path = self.catalog.begin(time.time())
        try:
            self.camera.start(path)
        except Exception as exc:
            self.catalog.finish(ident, time.time(), str(exc))
            raise
        self.segment_id = ident
        self.segment_start = time.time()
        self.catalog.status("recording", path.name)

    def _finish_segment(self, error: str = ""):
        if self.segment_id is None:
            return
        ident = self.segment_id
        self.segment_id = None
        try:
            self.camera.stop()
        except Exception as exc:
            error = error or f"finalizzazione SVO2 fallita: {exc}"
        self.catalog.finish(ident, time.time(), error)
        self.catalog.status("recording", "")
        if error:
            LOG.error("Segmento %s: %s", ident, error)

    def _close_camera(self, error: str = ""):
        try:
            self._finish_segment(error)
        finally:
            if self.camera:
                try:
                    self.camera.close()
                finally:
                    self.camera = None
                    self.catalog.status("camera", "disconnessa")
            if self.pose:
                self.pose.stop()
                self.pose = None

    def _save_snapshot(self, frame):
        # Il JPEG contiene un singolo frame a bassa risoluzione; nessun endpoint espone SVO2.
        image = cv2.resize(frame, (640, 360))
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            tmp = self.root / ".snapshot.jpg"
            tmp.write_bytes(encoded.tobytes())
            os.replace(tmp, self.root / "snapshot.jpg")

    def _analyse(self, frame, now: float, scheduled: bool):
        roi = self.config["roi"]
        if not scheduled and roi is None:
            return  # la modalità prudente non può estendere indefinitamente la fascia
        active_motion, ratio = self.motion.detect(frame, roi)
        height, width = frame.shape[:2]
        preview_width = min(640, width)
        preview = cv2.resize(frame, (preview_width, max(1, round(height * preview_width / width))))
        self.pose.submit(preview, roi)
        pose_result, pose_success, pose_error = self.pose.result()
        pose_active = pose_result is not None and now - pose_result[0] < 5 and pose_result[1]
        pose_healthy = pose_success > 0 and now - pose_success < 15 and not pose_error
        fail_open = roi is None or not pose_healthy
        if active_motion or pose_active:
            self.last_observed_activity = now
        if (fail_open and scheduled) or active_motion or pose_active:
            # Riduce le scritture SQLite; la finestra precedente copre gli intervalli.
            if now - self.last_activity >= 1.0:
                reason = "ROI non definita" if roi is None else ("YOLO non disponibile" if not pose_healthy else ("movimento" if active_motion else "posa"))
                self.catalog.activity(now, self.config["pre_seconds"], self.config["post_seconds"], reason)
                self.last_activity = now
        self.catalog.status("motion_ratio", f"{ratio:.4f}")
        self.catalog.status("pose", pose_error or ("attiva" if pose_active else "disponibile"))

    def step(self):
        now = time.time()
        if now >= self.next_config:
            self._reload_config()
            self.next_config = now + 5
        scheduled = in_schedule(self.config, datetime.now(timezone.utc))
        extended = self.camera is not None and now < self.catalog.latest_window_end()
        if not scheduled and not extended:
            if self.camera:
                self._close_camera()
            self._status("fuori orario")
            self.catalog.reconcile(now, self.config["pre_seconds"])
            time.sleep(1)
            return
        if now >= self.next_disk:
            self.disk_ok = self._disk_ok()
            self.next_disk = now + 2
        if not self.disk_ok:
            if self.camera:
                self._close_camera()
            self.catalog.reconcile(now, self.config["pre_seconds"])
            self._status("disco pieno", "Registrazione sospesa; liberare spazio manualmente")
            time.sleep(5)
            return
        if self.camera is None:
            self._open_camera()
            self._begin_segment()
            self.next_analysis = 0
        now = time.time()
        need_image = now >= self.next_analysis
        frame, stamp = self.camera.grab(need_image)
        if self.last_frame_ns is not None:
            gap_ms = (stamp - self.last_frame_ns) / 1e6
            if gap_ms <= 0 or gap_ms > max(70, 1_600 / self.config["fps"]):
                message = f"Discontinuità frame: {gap_ms:.1f} ms"
                self.catalog.status("frame_gap", message)
                self.last_gap = time.time()
                LOG.warning(message)
        self.last_frame_ns = stamp
        if need_image:
            self.next_analysis = now + 1 / self.config["analysis_fps"]
            if frame is None:
                raise RuntimeError("Frame analisi mancante")
            self._analyse(frame, now, scheduled)
            if now >= self.next_status:
                self._save_snapshot(frame)
            if (now - self.segment_start >= self.config["segment_seconds"]
                    and now - self.last_observed_activity >= self.config["post_seconds"]):
                # La rotazione ferma il grab: farla solo dopo un frame analizzato inattivo.
                self._finish_segment()
                self._begin_segment()
        if now >= self.next_status:
            if self.last_gap and now - self.last_gap >= 10:
                self.catalog.status("frame_gap", "")
                self.last_gap = 0.0
            self.catalog.status("last_frame", datetime.now(timezone.utc).isoformat())
            self.catalog.reconcile(now, self.config["pre_seconds"])
            self._status("registrazione")
            self.next_status = now + 5

    def run(self):
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)
        try:
            while not self.stop_requested:
                try:
                    self.step()
                except Exception as exc:
                    LOG.exception("Errore acquisizione")
                    self._status("errore", str(exc))
                    try:
                        self._close_camera(str(exc))
                    except Exception:
                        LOG.exception("Errore chiusura camera")
                    time.sleep(10)
        finally:
            try:
                self._close_camera()
            finally:
                self._status("arrestato")
                self.catalog.close()
