"""Movimento nella ROI e stima posa asincrona; nessuna inferenza blocca il grab."""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path

import cv2
import numpy as np


def roi_mask(shape, polygon):
    h, w = shape[:2]
    mask = np.zeros((h, w), np.uint8)
    if polygon is None:
        mask[:] = 255
    else:
        points = np.array([[round(x * (w - 1)), round(y * (h - 1))] for x, y in polygon], np.int32)
        cv2.fillPoly(mask, [points], 255)
    return mask


class MotionDetector:
    def __init__(self, threshold: float, pixels: int):
        self.threshold = threshold
        self.pixels = pixels
        self.background = None
        self.previous = None

    def detect(self, frame, polygon) -> tuple[bool, float]:
        small = cv2.resize(frame, (320, 180))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        mask = roi_mask(gray.shape, polygon)
        area = int(np.count_nonzero(mask))
        if area < 100:
            return True, 1.0  # configurazione ROI errata: conservare
        if self.background is None:
            self.background = gray.astype(np.float32)
            self.previous = gray
            return False, 0.0
        background = cv2.convertScaleAbs(self.background)
        delta_bg = cv2.absdiff(gray, background)
        delta_prev = cv2.absdiff(gray, self.previous)
        changed = ((delta_bg > self.pixels) | (delta_prev > self.pixels)) & (mask > 0)
        ratio = float(np.count_nonzero(changed)) / area
        cv2.accumulateWeighted(gray, self.background, 0.015)
        self.previous = gray
        return ratio >= self.threshold, ratio


class PoseWorker:
    def __init__(self, model_path: Path, confidence: float):
        self.model_path = model_path
        self.confidence = confidence
        self.queue = queue.Queue(maxsize=1)
        self._lock = threading.Lock()
        self.last_result = None  # (timestamp, active)
        self.last_success = 0.0
        self.error = "inizializzazione YOLO Pose in corso"
        self.thread = threading.Thread(target=self._run, daemon=True, name="pose")
        self.thread.start()

    def stop(self):
        try:
            self.queue.put_nowait(None)
        except queue.Full:
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(None)
            except queue.Empty:
                pass

    def submit(self, frame, polygon):
        try:
            self.queue.put_nowait((frame.copy(), polygon, time.time()))
        except queue.Full:
            pass

    def result(self):
        with self._lock:
            return self.last_result, self.last_success, self.error

    def _run(self):
        try:
            from ultralytics import YOLO
            model = YOLO(str(self.model_path))
        except Exception as exc:
            with self._lock:
                self.error = f"YOLO Pose non disponibile: {exc}"
            return
        while True:
            item = self.queue.get()
            if item is None:
                return
            frame, polygon, captured = item
            try:
                # Ultralytics espone box e keypoint; la zona è l'unico vincolo spaziale.
                output = model.predict(frame, conf=self.confidence, verbose=False, imgsz=640)[0]
                h, w = frame.shape[:2]
                mask = roi_mask(frame.shape, polygon)
                active = False
                if output.boxes is not None:
                    boxes = output.boxes.xyxy.cpu().numpy()
                    keypoints = output.keypoints.xy.cpu().numpy() if output.keypoints is not None else []
                    for i, (x1, y1, x2, y2) in enumerate(boxes):
                        candidates = [(int((x1+x2)/2), int(y2)), (int((x1+x2)/2), int((y1+y2)/2))]
                        if i < len(keypoints):
                            candidates += [(int(x), int(y)) for x, y in keypoints[i][5:11] if x > 0 and y > 0]
                        if any(0 <= x < w and 0 <= y < h and mask[y, x] for x, y in candidates):
                            active = True
                            break
                with self._lock:
                    self.last_result = (captured, active)
                    self.last_success = time.time()
                    self.error = ""
            except Exception as exc:
                with self._lock:
                    self.error = f"Inferenza YOLO Pose fallita: {exc}"
