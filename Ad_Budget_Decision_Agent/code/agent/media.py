"""Load creatives for the judgment call: images as-is (downscaled), videos as keyframes.

Keyframes: the opening (0 s), the end, every segment boundary in
video_segment_metrics, and any mm:ss timestamp the question flags.
Python records the exact timestamp of each still so the model cites real times.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path

MAX_SIDE = 512
MAX_FRAMES = 8


@dataclass
class Still:
    ad_id: str
    path: str            # dataset-relative media path
    t_ms: int | None     # None for a still image
    jpeg_b64: str

    @property
    def label(self) -> str:
        if self.t_ms is None:
            return f"{self.ad_id} image {self.path}"
        s = self.t_ms / 1000
        return f"{self.ad_id} video {self.path} frame at {int(s // 60):02d}:{s % 60:05.2f}"


def _encode(img):
    import cv2
    h, w = img.shape[:2]
    k = MAX_SIDE / max(h, w)
    if k < 1:
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise ValueError("jpeg encode failed")
    return base64.b64encode(buf.tobytes()).decode()


def video_duration_ms(path: Path) -> int:
    import cv2
    cap = cv2.VideoCapture(str(path))
    try:
        n, fps = cap.get(cv2.CAP_PROP_FRAME_COUNT), cap.get(cv2.CAP_PROP_FPS)
        return int(n / fps * 1000) if fps else 0
    finally:
        cap.release()


def question_timestamps_ms(question: str) -> list[int]:
    return [int(m) * 60000 + int(s) * 1000 for m, s in re.findall(r"\b(\d{1,2}):(\d{2})\b", question)]


def keyframe_times(duration_ms: int, segments: list[dict], question: str) -> list[int]:
    times = {0, max(duration_ms - 200, 0)}
    for s in segments:
        times.update({s["segment_start_ms"], max(s["segment_end_ms"] - 1, 0)})
    times.update(question_timestamps_ms(question))
    times = sorted(t for t in times if 0 <= t <= duration_ms)
    if len(times) > MAX_FRAMES:   # keep opening, end, and an even spread of the rest
        mid = times[1:-1]
        step = len(mid) / (MAX_FRAMES - 2)
        times = [times[0]] + [mid[int(i * step)] for i in range(MAX_FRAMES - 2)] + [times[-1]]
    return times


def load_stills(root: Path, ad_id: str, media_paths: list[str], segments: list[dict], question: str) -> list[Still]:
    import cv2
    out: list[Still] = []
    for rel in media_paths:
        p = root / rel
        if not p.exists():
            continue
        if p.suffix.lower() == ".mp4":
            dur = video_duration_ms(p)
            cap = cv2.VideoCapture(str(p))
            try:
                for t in keyframe_times(dur, segments, question):
                    cap.set(cv2.CAP_PROP_POS_MSEC, t)
                    ok, frame = cap.read()
                    if ok:
                        out.append(Still(ad_id, rel, t, _encode(frame)))
            finally:
                cap.release()
        else:
            img = cv2.imread(str(p))
            if img is not None:
                out.append(Still(ad_id, rel, None, _encode(img)))
    return out
