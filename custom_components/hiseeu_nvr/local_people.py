"""Opt-in local classification for channels without NVR target records."""

from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

import av
import requests

HASHES = {
    "param": "8543dccd5604ded10d06bdb2b2f702f8f2f1dac09652c81750f21bf0a6e3f1a8",
    "bin": "8d7f846cfc340a3ef66389f174a66819709f7182b9d35788ee1506679caac65e",
}
URL = "https://raw.githubusercontent.com/nihui/ncnn-assets/master/models/"


def weights(folder):
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    for ext, digest in HASHES.items():
        file = folder / f"nanodet_m.{ext}"
        if file.is_file() and sha256(file.read_bytes()).hexdigest() == digest:
            continue
        r = requests.get(URL + file.name, timeout=(5, 20))
        r.raise_for_status()
        if sha256(r.content).hexdigest() != digest:
            raise ValueError("Model checksum mismatch")
        file.write_bytes(r.content)
    return folder


class Detector:
    def __init__(self, folder):
        import ncnn
        import numpy as np

        self.ncnn = ncnn
        self.np = np
        self.lock = Lock()
        root = weights(folder)
        self.net = ncnn.Net()
        self.net.opt.num_threads = 1
        if self.net.load_param(str(root / "nanodet_m.param")) or self.net.load_model(
            str(root / "nanodet_m.bin")
        ):
            raise ValueError("Cannot load NanoDet")

    def score(self, frame):
        """Use the highest COCO person score across the three NanoDet-M heads."""
        ncnn = self.ncnn
        img = frame.reformat(width=320, height=180, format="bgr24").to_ndarray()
        mat = ncnn.Mat.from_pixels(img, ncnn.Mat.PixelType.PIXEL_BGR, 320, 180)
        padded = ncnn.copy_make_border(
            mat, 6, 6, 0, 0, ncnn.BorderType.BORDER_CONSTANT, 0
        )
        padded.substract_mean_normalize(
            [103.53, 116.28, 123.675], [0.017429, 0.017507, 0.017125]
        )
        with self.lock:
            ex = self.net.create_extractor()
            if ex.input("input.1", padded):
                raise ValueError
            best = 0.0
            for name in ("792", "814", "836"):
                rc, pred = ex.extract(name)
                if rc:
                    raise ValueError
                scores = self.np.asarray(pred).reshape(-1, 80)
                best = max(best, float(scores[:, 0].max()))
            return best


class Gate:
    """Require two positives and re-arm after a clear period."""

    def __init__(self):
        self.last = None
        self.active = False

    def accept(self, score, t):
        if score < 0.5:
            return False
        delta = t - self.last if self.last is not None else float("inf")
        self.last = t
        if delta >= 15:
            self.active = False
        if delta > 2.5 or self.active:
            return False
        self.active = True
        return True


def start_worker(client, n, model, report):
    """Keep decoding off the HA loop and stop on unload."""
    stop = Event()

    def run():
        gate = Gate()
        while not stop.is_set():
            try:
                with av.open(
                    client.preview_url(n),
                    options={"rtsp_transport": "tcp", "analyzeduration": "1000000"},
                    timeout=(8, 8),
                ) as stream:
                    stream.streams.video[0].thread_count = 1
                    sample = 0
                    for f in stream.decode(video=0):
                        if stop.is_set():
                            return
                        now = monotonic()
                        if now < sample:
                            continue
                        sample = now + 0.95
                        score = model.score(f)
                        report(True, gate.accept(score, now), score)
            except (av.error.FFmpegError, OSError, RuntimeError, TypeError, ValueError):
                # libav exceptions can contain credentials.
                pass
            if not stop.is_set():
                report(False, False, 0.0)
                stop.wait(15)

    Thread(target=run, daemon=True, name=f"Hiseeu preview {n}").start()
    return stop.set
