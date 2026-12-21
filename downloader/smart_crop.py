"""Smart face-tracking crop trajectory builder (MediaPipe Tasks / legacy Solutions / OpenCV Haar)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

logger = logging.getLogger(__name__)

MAX_SAMPLE_FRAMES = 96
MAX_KEYFRAMES = 12
DEADZONE_DELTA = 0.035
SMOOTHING_ALPHA = 0.35

DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "blaze_face_short_range.tflite"


@dataclass(frozen=True)
class SmartCropResult:
    crop_x_expr: str | None
    engine: str  # 'mediapipe_tasks' | 'mediapipe_solutions' | 'opencv_haar' | 'center_fallback'
    faces_found: int
    samples_analyzed: int


def smooth_trajectory(
    observations: list[tuple[float, float | None]],
    *,
    alpha: float = SMOOTHING_ALPHA,
    deadzone: float = DEADZONE_DELTA,
) -> list[tuple[float, float]]:
    """Fill missing face detections and apply deadzone + EMA smoothing to normalized x centers."""
    if not observations:
        return []

    times = [t for t, _ in observations]
    raw_xs = [x for _, x in observations]

    known_indices = [i for i, x in enumerate(raw_xs) if x is not None]
    if not known_indices:
        return []

    # Forward/backward fill missing detections cleanly
    filled: list[float] = [0.5] * len(raw_xs)
    first_idx = known_indices[0]
    first_val = float(np.clip(raw_xs[first_idx], 0.0, 1.0))  # type: ignore[arg-type]
    for i in range(first_idx + 1):
        filled[i] = first_val

    last_val = first_val
    for i in range(first_idx + 1, len(raw_xs)):
        if raw_xs[i] is not None:
            last_val = float(np.clip(raw_xs[i], 0.0, 1.0))  # type: ignore[arg-type]
        filled[i] = last_val

    smoothed: list[tuple[float, float]] = [(times[0], filled[0])]
    current = filled[0]
    for i in range(1, len(filled)):
        target = filled[i]
        if abs(target - current) >= deadzone:
            current = current + alpha * (target - current)
        smoothed.append((times[i], round(float(np.clip(current, 0.0, 1.0)), 4)))
    return smoothed


def compress_keyframes(
    points: list[tuple[float, float]],
    *,
    max_keyframes: int = MAX_KEYFRAMES,
) -> list[tuple[float, float]]:
    """Subsample smoothed trajectory to at most `max_keyframes` points preserving endpoints."""
    if len(points) <= max_keyframes:
        return list(points)
    indices = np.linspace(0, len(points) - 1, max_keyframes).astype(int)
    deduped: list[tuple[float, float]] = []
    seen_t: set[float] = set()
    for idx in indices:
        t, x = points[int(idx)]
        rt = round(float(t), 3)
        if rt not in seen_t:
            seen_t.add(rt)
            deduped.append((rt, round(float(x), 4)))
    return deduped


def build_crop_x_expression(keyframes: list[tuple[float, float]]) -> str | None:
    """Build a safe piecewise-linear FFmpeg `crop` x expression using `t`, `iw`, `ow`."""
    if not keyframes:
        return None
    if len(keyframes) == 1:
        cx = keyframes[0][1]
        return f"clip({cx:.4f}*iw-ow/2,0,iw-ow)"

    # Build nested `if(lt(t,t1), seg0, ...)` from right to left.
    expr = f"{keyframes[-1][1]:.4f}"
    for i in range(len(keyframes) - 2, -1, -1):
        t0, x0 = keyframes[i]
        t1, x1 = keyframes[i + 1]
        dt = t1 - t0
        if dt <= 1e-4:
            continue
        if abs(x1 - x0) < 0.005:
            seg = f"{x0:.4f}"
        else:
            slope = (x1 - x0) / dt
            seg = f"({x0:.4f}+({slope:.6f})*(t-{t0:.3f}))"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"

    return f"clip(({expr})*iw-ow/2,0,iw-ow)"


def _build_face_detector() -> tuple[str, Callable[[np.ndarray], float | None], Callable[[], None]]:
    """Initialize best available local face detector without crashing on API version changes."""
    # 1. MediaPipe Tasks API (mediapipe >= 0.10 / 1.x) when local .tflite model is configured/present
    model_env = os.environ.get("MEDIAPIPE_FACE_MODEL_PATH", "")
    model_path = Path(model_env) if model_env else DEFAULT_MODEL_PATH
    if model_path.is_file():
        try:
            import mediapipe as mp  # type: ignore

            if hasattr(mp, "tasks") and hasattr(mp.tasks, "vision"):
                BaseOptions = mp.tasks.BaseOptions
                FaceDetector = mp.tasks.vision.FaceDetector
                FaceDetectorOptions = mp.tasks.vision.FaceDetectorOptions
                options = FaceDetectorOptions(
                    base_options=BaseOptions(model_asset_path=str(model_path)),
                    min_detection_confidence=0.5,
                )
                detector = FaceDetector.create_from_options(options)

                def _detect_tasks(bgr_frame: np.ndarray) -> float | None:
                    h, w = bgr_frame.shape[:2]
                    if w <= 0 or h <= 0:
                        return None
                    rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
                    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    result = detector.detect(mp_image)
                    if not result.detections:
                        return None
                    best = max(
                        result.detections,
                        key=lambda d: d.bounding_box.width * d.bounding_box.height,
                    )
                    bb = best.bounding_box
                    return (bb.origin_x + bb.width / 2.0) / float(w)

                return "mediapipe_tasks", _detect_tasks, detector.close
        except Exception as exc:
            logger.warning("MediaPipe Tasks FaceDetector unavailable (%s); trying fallback.", exc)

    # 2. Legacy MediaPipe Solutions API (mediapipe <= 0.10.21)
    try:
        import mediapipe as mp  # type: ignore

        if hasattr(mp, "solutions") and hasattr(mp.solutions, "face_detection"):
            detector = mp.solutions.face_detection.FaceDetection(
                model_selection=1,
                min_detection_confidence=0.5,
            )

            def _detect_legacy(bgr_frame: np.ndarray) -> float | None:
                rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
                result = detector.process(rgb)
                if not result.detections:
                    return None
                best = max(
                    result.detections,
                    key=lambda d: d.location_data.relative_bounding_box.width
                    * d.location_data.relative_bounding_box.height,
                )
                box = best.location_data.relative_bounding_box
                return float(box.xmin + box.width / 2.0)

            return "mediapipe_solutions", _detect_legacy, detector.close
    except Exception as exc:
        logger.warning("Legacy MediaPipe FaceDetection unavailable (%s); trying OpenCV Haar.", exc)

    # 3. OpenCV bundled Haar Cascade (always available offline with opencv-python-headless)
    cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    cascade = cv2.CascadeClassifier(str(cascade_path))
    if cascade.empty():
        return "center_fallback", lambda _f: None, lambda: None

    def _detect_haar(bgr_frame: np.ndarray) -> float | None:
        h, w = bgr_frame.shape[:2]
        if w <= 0 or h <= 0:
            return None
        scale = min(1.0, 480.0 / float(w))
        small = cv2.resize(bgr_frame, (max(1, int(w * scale)), max(1, int(h * scale)))) if scale < 1.0 else bgr_frame
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=5, minSize=(28, 28))
        if len(faces) == 0:
            return None
        fx, _fy, fw, fh = max(faces, key=lambda rect: rect[2] * rect[3])
        return (fx + fw / 2.0) / float(small.shape[1])

    return "opencv_haar", _detect_haar, lambda: None


def compute_smart_crop_expression(
    video_path: str | Path,
    *,
    start_time: float | None = None,
    end_time: float | None = None,
    playback_speed: float = 1.0,
    max_samples: int = MAX_SAMPLE_FRAMES,
) -> SmartCropResult:
    """Analyze faces inside `[start_time, end_time]` and produce an FFmpeg crop `x` expression."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return SmartCropResult(None, "center_fallback", 0, 0)

    engine, detect_fn, close_fn = _build_face_detector()
    if engine == "center_fallback":
        cap.release()
        return SmartCropResult(None, "center_fallback", 0, 0)

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        total_frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        video_duration = total_frames / fps if (fps > 0 and total_frames > 0) else 0.0

        eff_start = max(0.0, float(start_time or 0.0))
        eff_end = float(end_time) if end_time is not None else video_duration
        if video_duration > 0:
            eff_end = min(video_duration, eff_end)
        span = max(0.0, eff_end - eff_start)

        if span <= 0:
            return SmartCropResult(None, "center_fallback", 0, 0)

        sample_count = max(1, min(max_samples, int(round(span * 2.0)) or 1))
        sample_times = np.linspace(eff_start, max(eff_start, eff_end - 0.05), sample_count)
        speed = playback_speed if playback_speed > 0 else 1.0

        observations: list[tuple[float, float | None]] = []
        faces_found = 0
        for t in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            cx = detect_fn(frame)
            if cx is not None:
                faces_found += 1
            out_t = max(0.0, (float(t) - eff_start) / speed)
            observations.append((out_t, cx))

        if faces_found == 0:
            return SmartCropResult(None, "center_fallback", 0, len(observations))

        smoothed = smooth_trajectory(observations)
        keyframes = compress_keyframes(smoothed, max_keyframes=MAX_KEYFRAMES)
        expr = build_crop_x_expression(keyframes)
        return SmartCropResult(expr, engine, faces_found, len(observations))
    except Exception as exc:
        logger.warning("Smart crop tracking failed (%s); falling back to center crop.", exc)
        return SmartCropResult(None, "center_fallback", 0, 0)
    finally:
        close_fn()
        cap.release()
