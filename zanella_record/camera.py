"""Adattatore alla ZED X One. pyzed è fornito dall'installazione dello ZED SDK."""
from __future__ import annotations

import numpy as np


class ZedOneCamera:
    def __init__(self, fps: int, resolution: str = "HD4K"):
        import pyzed.sl as sl
        self.sl = sl
        self.camera = sl.CameraOne()
        params = sl.InitParametersOne()
        try:
            params.camera_resolution = getattr(sl.RESOLUTION, resolution)
        except AttributeError as exc:
            raise RuntimeError(f"Lo ZED SDK non espone RESOLUTION.{resolution}") from exc
        params.camera_fps = int(fps)
        result = self.camera.open(params)
        if result != sl.ERROR_CODE.SUCCESS:
            raise RuntimeError(f"Apertura ZED X One fallita: {result}")
        self.image = sl.Mat()
        self.preview_resolution = sl.Resolution(640, 360)
        self.recording = False

    def start(self, path):
        result = self.camera.enable_recording(
            self.sl.RecordingParameters(str(path), self.sl.SVO_COMPRESSION_MODE.H265)
        )
        if result != self.sl.ERROR_CODE.SUCCESS:
            raise RuntimeError(f"Avvio SVO2 fallito: {result}")
        self.recording = True

    def grab(self, image: bool = False):
        result = self.camera.grab()
        if result != self.sl.ERROR_CODE.SUCCESS:
            raise RuntimeError(f"Grab ZED fallito: {result}")
        stamp = self.camera.get_timestamp(self.sl.TIME_REFERENCE.IMAGE).get_nanoseconds()
        frame = None
        if image:
            result = self.camera.retrieve_image(self.image, resolution=self.preview_resolution)
            if result != self.sl.ERROR_CODE.SUCCESS:
                raise RuntimeError(f"Anteprima ZED fallita: {result}")
            frame = np.ascontiguousarray(self.image.get_data()[:, :, :3])
        return frame, int(stamp)

    def stop(self):
        if self.recording:
            self.camera.disable_recording()
            self.recording = False

    def close(self):
        try:
            self.stop()
        finally:
            self.camera.close()
