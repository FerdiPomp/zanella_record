from datetime import datetime, timezone
import sys
import time
import types
import json

import numpy as np
import pytest

from zanella_record.config import DEFAULTS, apply_scene, in_schedule, load, validate
from zanella_record.detector import MotionDetector, PoseWorker, roi_mask


def test_motion_inside_roi_only():
    detector = MotionDetector(0.01, 10)
    base = np.zeros((180, 320, 3), np.uint8)
    roi = [[0, 0], [0.5, 0], [0.5, 1], [0, 1]]
    assert detector.detect(base, roi)[0] is False
    outside = base.copy()
    outside[30:80, 200:280] = 255
    assert detector.detect(outside, roi)[0] is False
    inside = base.copy()
    inside[30:80, 30:80] = 255
    assert detector.detect(inside, roi)[0] is True


def test_bad_roi_fails_open():
    detector = MotionDetector(0.01, 10)
    frame = np.zeros((180, 320, 3), np.uint8)
    assert detector.detect(frame, [[0, 0], [0, 0], [0, 0]])[0]


def test_config_and_overnight_schedule():
    cfg = validate({"schedule_start": "22:00", "schedule_end": "06:00"})
    assert in_schedule(cfg, datetime(2025, 1, 1, 23, 0, tzinfo=timezone.utc))
    assert not in_schedule(cfg, datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        validate({"roi": [[0, 0], [2, 0], [0, 1]]})
    with pytest.raises(ValueError):
        validate({"resolution": "HD4K", "fps": 30})


def test_scene_profile_and_legacy_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"fps": 30, "roi": None, "schedule_start": "07:00"}))
    old = load(path)
    assert old["resolution"] == "AUTO" and old["fps"] == 30
    new = apply_scene(path)
    assert new["resolution"] == "HD4K" and new["fps"] == 15
    assert new["schedule_start"] == "07:00"
    assert max(x for x, _ in new["roi"]) == 0.94


def test_scene_roi_covers_work_path_but_not_windows():
    mask = roi_mask((180, 320), DEFAULTS["roi"])
    for x, y in ((0.21, 0.56), (0.44, 0.46), (0.53, 0.42), (0.83, 0.79)):
        assert mask[round(y * 179), round(x * 319)]
    assert mask[round(0.14 * 179), round(0.91 * 319)] == 0


def test_pose_worker_marks_person_inside_roi(monkeypatch, tmp_path):
    class Tensor:
        def cpu(self): return self
        def numpy(self): return np.array([[10, 10, 80, 100]], dtype=float)

    class Model:
        def __init__(self, path): pass
        def predict(self, frame, **kwargs):
            return [types.SimpleNamespace(boxes=types.SimpleNamespace(xyxy=Tensor()), keypoints=None)]

    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=Model))
    worker = PoseWorker(tmp_path / "model.pt", 0.35)
    worker.submit(np.zeros((180, 320, 3), np.uint8), [[0, 0], [0.5, 0], [0.5, 1], [0, 1]])
    deadline = time.time() + 2
    while worker.result()[1] == 0 and time.time() < deadline:
        time.sleep(0.01)
    assert worker.result()[0][1] is True
    worker.stop()
