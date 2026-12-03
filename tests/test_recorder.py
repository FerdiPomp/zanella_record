import time

import numpy as np

from zanella_record.catalog import Catalog
from zanella_record.config import save
from zanella_record.recorder import Recorder


class FakeCamera:
    frames = 0

    def __init__(self, fps, resolution):
        self.path = None

    def start(self, path):
        self.path = path
        path.write_bytes(b"SVO2")

    def grab(self, image=False):
        FakeCamera.frames += 1
        return (np.zeros((180, 320, 3), np.uint8) if image else None,
                FakeCamera.frames * 33_333_333)

    def stop(self):
        self.path.write_bytes(self.path.read_bytes() + b"END")

    def close(self):
        pass


class FakePose:
    def __init__(self, path, confidence):
        pass

    def submit(self, frame, roi):
        pass

    def result(self):
        return None, 0.0, "modello indisponibile"

    def stop(self):
        pass


def test_fails_open_when_pose_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr("zanella_record.recorder.in_schedule", lambda *_: True)
    save(tmp_path / "config.json", {"roi": [[0, 0], [1, 0], [1, 1]],
                                    "schedule_start": "00:00", "schedule_end": "23:59",
                                    "min_free_gb": 0.1})
    rec = Recorder(tmp_path, camera_factory=FakeCamera, pose_factory=FakePose)
    rec._disk_ok = lambda: True
    rec.step()
    assert rec.catalog.latest_window_end() > time.time()
    assert rec.catalog.statuses()["pose"] == "modello indisponibile"
    rec._close_camera()
    rec.catalog.reconcile(time.time() + 500, rec.config["pre_seconds"])
    assert len(rec.catalog.clips()) == 1
    rec.catalog.close()


def test_no_roi_does_not_extend_outside_schedule(tmp_path):
    rec = Recorder(tmp_path, camera_factory=FakeCamera, pose_factory=FakePose)
    rec.pose = FakePose(None, 0.35)
    rec._analyse(np.zeros((180, 320, 3), np.uint8), time.time(), scheduled=False)
    assert rec.catalog.latest_window_end() == 0
    rec.catalog.close()


def test_rotation_and_low_disk_finalize(tmp_path, monkeypatch):
    monkeypatch.setattr("zanella_record.recorder.in_schedule", lambda *_: True)
    monkeypatch.setattr("zanella_record.recorder.time.sleep", lambda *_: None)
    rec = Recorder(tmp_path, camera_factory=FakeCamera, pose_factory=FakePose)
    available = True
    rec._disk_ok = lambda: available
    rec.step()
    first_id = rec.segment_id
    rec.segment_start -= rec.config["segment_seconds"] + 1
    rec.next_analysis = 0
    rec.step()
    assert rec.segment_id != first_id
    assert rec.catalog.db.execute("SELECT state FROM segments WHERE id=?", (first_id,)).fetchone()[0] == "closed"
    available = False
    rec.next_disk = 0
    rec.step()
    assert rec.camera is None and rec.segment_id is None
    assert rec.catalog.statuses()["state"] == "disco pieno"
    assert rec.catalog.db.execute("SELECT COUNT(*) FROM segments WHERE state='closed'").fetchone()[0] == 2
    rec.catalog.close()


def test_rotation_waits_until_observed_activity_ends(tmp_path, monkeypatch):
    monkeypatch.setattr("zanella_record.recorder.in_schedule", lambda *_: True)
    rec = Recorder(tmp_path, camera_factory=FakeCamera, pose_factory=FakePose)
    rec._disk_ok = lambda: True
    rec.step()
    first_id = rec.segment_id
    rec.motion.detect = lambda *_: (True, 0.1)
    rec.segment_start -= rec.config["segment_seconds"] + 1
    rec.next_analysis = 0
    rec.step()
    assert rec.segment_id == first_id
    assert rec.last_observed_activity > 0

    rec.motion.detect = lambda *_: (False, 0.0)
    rec.last_observed_activity = time.time() - rec.config["post_seconds"] - 1
    rec.next_analysis = 0
    rec.step()
    assert rec.segment_id != first_id
    rec._close_camera()
    rec.catalog.close()


def test_frame_gap_status_clears_after_stable_capture(tmp_path, monkeypatch):
    monkeypatch.setattr("zanella_record.recorder.in_schedule", lambda *_: True)
    rec = Recorder(tmp_path, camera_factory=FakeCamera, pose_factory=FakePose)
    rec._disk_ok = lambda: True
    rec.catalog.status("frame_gap", "Discontinuità frame: 133.3 ms")
    rec.last_gap = time.time() - 11
    rec.step()
    assert rec.catalog.statuses()["frame_gap"] == ""
    rec._close_camera()
    rec.catalog.close()
