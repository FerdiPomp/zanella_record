import sys
import types

import numpy as np

from zanella_record.camera import ZedOneCamera


def test_camera_one_calls_sdk_and_finalizes(monkeypatch, tmp_path):
    events = []

    class FakeMat:
        def get_data(self):
            return np.zeros((2, 3, 4), np.uint8)

    class FakeTimestamp:
        def get_nanoseconds(self):
            return 123456789

    class FakeCameraOne:
        def open(self, params):
            events.append(("open", params.camera_fps, params.camera_resolution))
            return 0

        def enable_recording(self, params):
            events.append(("record", params[0]))
            return 0

        def grab(self):
            events.append(("grab",))
            return 0

        def get_timestamp(self, reference):
            return FakeTimestamp()

        def retrieve_image(self, image, resolution=None):
            events.append(("image", resolution))
            return 0

        def disable_recording(self):
            events.append(("stop",))

        def close(self):
            events.append(("close",))

    fake = types.SimpleNamespace(CameraOne=FakeCameraOne, InitParametersOne=lambda: types.SimpleNamespace(),
                                 Mat=FakeMat, Resolution=lambda width, height: (width, height),
                                 RESOLUTION=types.SimpleNamespace(AUTO=0, HD4K=1),
                                 ERROR_CODE=types.SimpleNamespace(SUCCESS=0),
                                 SVO_COMPRESSION_MODE=types.SimpleNamespace(H265=1),
                                 TIME_REFERENCE=types.SimpleNamespace(IMAGE=0),
                                 RecordingParameters=lambda path, codec: (path, codec))
    monkeypatch.setitem(sys.modules, "pyzed", types.ModuleType("pyzed"))
    monkeypatch.setitem(sys.modules, "pyzed.sl", fake)
    camera = ZedOneCamera(15, "HD4K")
    camera.start(tmp_path / "test.svo2")
    frame, stamp = camera.grab(True)
    assert frame.shape == (2, 3, 3) and stamp == 123456789
    camera.close()
    assert [e[0] for e in events] == ["open", "record", "grab", "image", "stop", "close"]
    assert events[0] == ("open", 15, 1)
    assert events[3] == ("image", (640, 360))
