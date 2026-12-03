import time
import sys
import types

import numpy as np

from zanella_record.cli import inspect_probes, probe_camera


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
    assert "anteprima=(2, 3, 3), SVO=HD4K" in output
    assert len(list((tmp_path / "probes").glob("*.svo2"))) == 2


def test_inspect_probes_reads_recorded_frames_and_interfile_gap(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "probes"
    folder.mkdir()
    for name in ("1.svo2", "2.svo2"):
        (folder / name).write_bytes(b"SVO")

    class InputType:
        def set_from_svo_file(self, path):
            self.path = path

    class Camera:
        def open(self, init):
            self.stamps = ([0, 66_666_667] if init.input.path.endswith("1.svo2")
                           else [333_333_333, 400_000_000])
            self.position = 0
            return 0

        def get_svo_number_of_frames(self):
            return 2

        def get_init_parameters(self):
            return types.SimpleNamespace(camera_fps=0)

        def grab(self):
            if self.position == len(self.stamps):
                return 1
            self.position += 1
            return 0

        def get_timestamp(self, _):
            return types.SimpleNamespace(get_nanoseconds=lambda: self.stamps[self.position - 1])

        def close(self):
            pass

    sl = types.ModuleType("pyzed.sl")
    sl.InputType = InputType
    sl.InitParametersOne = lambda: types.SimpleNamespace()
    sl.CameraOne = Camera
    sl.ERROR_CODE = types.SimpleNamespace(SUCCESS=0, END_OF_SVOFILE_REACHED=1)
    sl.TIME_REFERENCE = types.SimpleNamespace(IMAGE=0)
    pyzed = types.ModuleType("pyzed")
    pyzed.sl = sl
    monkeypatch.setitem(sys.modules, "pyzed", pyzed)
    monkeypatch.setitem(sys.modules, "pyzed.sl", sl)

    inspect_probes(tmp_path)
    output = capsys.readouterr().out
    assert output.count("frame_letti=2, frame_dichiarati=2") == 2
    assert output.count("fps_da_timestamp=15.00") == 2
    assert "gap_fra_file=266.7 ms" in output
