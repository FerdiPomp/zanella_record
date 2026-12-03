import time

import numpy as np

from zanella_record.cli import probe_camera


def test_probe_creates_two_segments_and_reports_gap(tmp_path, monkeypatch, capsys):
    class Camera:
        stamp = 0

        def __init__(self, fps, resolution):
            assert (fps, resolution) == (15, "HD4K")
            self.path = None

        def start(self, path):
            self.path = path
            path.write_bytes(b"SVO")

        def grab(self, image=False):
            time.sleep(0.01)
            Camera.stamp += 66_666_667
            return (np.zeros((2, 3, 3), np.uint8) if image else None, Camera.stamp)

        def stop(self):
            self.path.write_bytes(self.path.read_bytes() + b"END")

        def close(self):
            pass

    monkeypatch.setattr("zanella_record.camera.ZedOneCamera", Camera)
    probe_camera(tmp_path, 0.05)
    output = capsys.readouterr().out
    assert "Segmento 1" in output and "Segmento 2" in output
    assert "immagine=(2, 3, 3)" in output
    assert len(list((tmp_path / "probes").glob("*.svo2"))) == 2
