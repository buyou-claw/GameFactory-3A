"""
operators/gen_music/metrics/__init__.py

Music-bed scoring — reads the WAV and `music.json` the operator wrote and returns
flat, JSON-serializable metrics.

Contract (`agent_skills/develop_harness/operatar_require.md` R6):
  * single entry point `evaluate(result, task) -> dict[str, float]`
  * reads artifacts from `result["output_dir"]`; never regenerates anything
  * flat floats only
  * a missing or corrupt artifact yields `0.0` for the failing metrics plus an
    `"error"` string key, and never raises

The loudness figures are **re-measured from the WAV**, not copied out of
`music.json`. That is the point of the file: it is the independent check that the
normalization the operator claims actually happened.
"""
from __future__ import annotations

import json
import wave
from pathlib import Path
from typing import Any

MUSIC_FILENAME = "music.wav"
INFO_FILENAME = "music.json"
EXPECTED_INFO_VERSION = "gamefactory3a.music_info.v1"

#: Delivery sample rate game audio runs at.
EXPECTED_SAMPLE_RATE = 48_000

#: Integrated-loudness tolerance, in LU. Within this of the target scores 1.0.
LOUDNESS_TOLERANCE_LU = 1.0

#: Seam ratio at or below this is a clean loop. Matches `loop_seams.SEAM_TOLERANCE`.
SEAM_TOLERANCE = 1.0

#: Peak ceiling in dBTP the file must respect.
PEAK_CEILING_DBTP = -1.0

METRIC_KEYS = (
    "info_ok",
    "decode_ok",
    "sample_rate_ok",
    "channels",
    "duration_sec",
    "loudness_ok",
    "loudness_error_lu",
    "peak_ok",
    "peak_ceiling_headroom_db",
    "loop_seamless",
    "loop_seam_ratio",
    "not_clipped",
)


def _failed(message: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["error"] = message
    return metrics


def read_wav(path: Path) -> tuple[Any, int, int]:
    """
    Decode a PCM WAV into `(waveform[channels, samples] float64, sample_rate, channels)`.

    Only integer PCM is read, which is what the operator writes. Anything else is
    reported as an unreadable artifact rather than silently coerced.
    """
    import numpy as np

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.getnframes()
        raw = handle.readframes(frames)
    if width != 2:
        raise ValueError(f"expected 16-bit PCM, got {width * 8}-bit")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).T
    else:
        data = data[None, :]
    return data, int(rate), int(channels)


def evaluate(result: dict, task: dict | None = None) -> dict[str, Any]:
    """
    Score one generated music bed.

    Args:
        result: The operator's return dict. Only `output_dir` is used.
        task:   Original task dict. Read for an optional `target_lufs` /
                `loop_required` override; the artifact's own metadata wins.

    Returns:
        Flat `{metric: float}`. On a missing or unreadable artifact every metric is
        `0.0` plus an `"error"` string.
    """
    import numpy as np

    from operators.gen_music.funcs import loop_seams, measure_loudness

    task = task or {}
    output_dir = result.get("output_dir")
    if not output_dir:
        return _failed("result has no output_dir")

    task_dir = Path(output_dir)
    if not (task_dir / MUSIC_FILENAME).is_file():
        return _failed(f"{MUSIC_FILENAME} not found in {task_dir}")

    info: dict[str, Any] = {}
    info_path = task_dir / INFO_FILENAME
    if info_path.is_file():
        try:
            loaded = json.loads(info_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("schema_version") == EXPECTED_INFO_VERSION:
                info = loaded
        except (OSError, json.JSONDecodeError):
            info = {}

    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["info_ok"] = 1.0 if info else 0.0

    try:
        waveform, rate, channels = read_wav(task_dir / MUSIC_FILENAME)
    except Exception as exc:  # a bad artifact is a score, not a crash
        metrics["error"] = f"could not decode {MUSIC_FILENAME}: {exc}"
        return metrics
    metrics["decode_ok"] = 1.0

    metrics["channels"] = float(channels)
    metrics["duration_sec"] = round(float(waveform.shape[-1] / rate), 4)
    rate_ok = rate == EXPECTED_SAMPLE_RATE
    metrics["sample_rate_ok"] = 1.0 if rate_ok else 0.0

    # ── loudness, re-measured from the file ───────────────────────────────────
    target = float(info.get("target_lufs", task.get("target_lufs", -16.0)))
    loudness = measure_loudness.integrated_loudness(waveform, rate)
    if loudness is None:
        metrics["error"] = "loudness is undefined (silent or shorter than one 400 ms block)"
    else:
        error = abs(float(loudness) - target)
        metrics["loudness_error_lu"] = round(error, 4)
        metrics["loudness_ok"] = 1.0 if error <= LOUDNESS_TOLERANCE_LU else 0.0

    # ── peaks ─────────────────────────────────────────────────────────────────
    peak = measure_loudness.true_peak(waveform, rate)
    peak_dbtp = 20.0 * float(np.log10(peak)) if peak > 0 else float("-inf")
    metrics["peak_ok"] = 1.0 if peak_dbtp <= PEAK_CEILING_DBTP else 0.0
    metrics["peak_ceiling_headroom_db"] = (
        round(PEAK_CEILING_DBTP - peak_dbtp, 4) if peak > 0 else 0.0
    )
    metrics["not_clipped"] = 1.0 if float(np.max(np.abs(waveform))) < 1.0 else 0.0

    # ── loop quality ──────────────────────────────────────────────────────────
    ratio = loop_seams.seam_ratio(waveform, rate)
    metrics["loop_seam_ratio"] = ratio
    loop_required = bool(info.get("loop_required", task.get("loop_required", True)))
    if loop_required:
        metrics["loop_seamless"] = 1.0 if ratio <= SEAM_TOLERANCE else 0.0
    else:
        # A one-shot needs no seam at all; scoring the join would be noise.
        metrics["loop_seamless"] = 1.0

    return metrics


__all__ = [
    "EXPECTED_INFO_VERSION",
    "EXPECTED_SAMPLE_RATE",
    "INFO_FILENAME",
    "LOUDNESS_TOLERANCE_LU",
    "METRIC_KEYS",
    "MUSIC_FILENAME",
    "PEAK_CEILING_DBTP",
    "SEAM_TOLERANCE",
    "evaluate",
    "read_wav",
]
