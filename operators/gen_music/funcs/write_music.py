"""
operators/gen_music/funcs/write_music.py

Turn a music model's raw output into a delivery-ready bed, and report what changed.

Everything a game audio bus cares about is settled here, before the artifact
exists: sample rate, channel count, integrated loudness against a target, and a
true-peak ceiling that the loudness gain must not violate. Doing it in one pure
step means the numbers in `music.json` describe the file that was actually
written, not the model's raw output.

Pure function: waveform dict in, waveform dict + metadata out. No disk.
"""
from __future__ import annotations

from typing import Any

from operators.gen_music.funcs import loop_seams as _loop_seams
from operators.gen_music.funcs import measure_loudness

#: Target integrated loudness for game music beds. Calibrated to sit under
#: dialogue and effects without ducking them; -14 LUFS is the common streaming
#: target, and interactive mixes usually want a little more headroom still.
DEFAULT_TARGET_LUFS = -16.0

#: True-peak ceiling in dBTP. -1.0 dBTP is the conventional delivery ceiling:
#: it leaves room for lossy-codec overshoot.
DEFAULT_TRUE_PEAK_CEILING_DBTP = -1.0

#: Delivery sample rate for game audio.
DEFAULT_SAMPLE_RATE = 48_000


def _db_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _linear_to_db(value: float) -> float:
    import math

    if value <= 0.0:
        return float("-inf")
    return 20.0 * math.log10(value)


def coerce_waveform(music_result) -> tuple[Any, int]:
    """
    Normalize a model result into `(waveform[channels, samples] float64, sample_rate)`.

    Accepts the same dict shape as the audio operator (`waveform` + `sample_rate`)
    so both asset families can share a model backend, and transposes a
    samples-first array when the channel count makes the intent unambiguous.

    Raises:
        TypeError: the model returned something that is not a dict.
        ValueError: the dict lacks `waveform`/`sample_rate`, or the audio is empty.
    """
    import numpy as np

    if not isinstance(music_result, dict):
        raise TypeError("Music models must return a dict with waveform and sample_rate.")
    if "waveform" not in music_result or "sample_rate" not in music_result:
        raise ValueError("Music model result is missing `waveform` or `sample_rate`.")

    waveform = np.asarray(music_result["waveform"], dtype=np.float64)
    if waveform.ndim == 1:
        waveform = waveform[None, :]
    if waveform.ndim != 2 or waveform.shape[-1] == 0:
        raise ValueError(f"Expected non-empty [channels, samples] audio, got {waveform.shape}")
    if waveform.shape[0] > waveform.shape[1] and waveform.shape[1] <= 8:
        waveform = waveform.T
    return waveform, int(music_result["sample_rate"])


def resample(waveform, source_rate: int, target_rate: int):
    """
    Linear-interpolation resampling to the delivery rate.

    Linear interpolation is a modest-quality resampler and is chosen on purpose:
    the alternative is a dependency, and at game-music bandwidths the difference
    is below what the loudness gate can see. If a bed ever needs better, replace
    this one function.
    """
    import numpy as np

    if source_rate == target_rate or waveform.shape[-1] == 0:
        return waveform
    samples = waveform.shape[-1]
    positions = np.linspace(0.0, samples - 1.0, max(int(round(samples * target_rate / source_rate)), 1))
    left = np.floor(positions).astype(np.int64)
    right = np.minimum(left + 1, samples - 1)
    frac = positions - left
    return waveform[:, left] * (1.0 - frac) + waveform[:, right] * frac


def to_channels(waveform, channels: int):
    """Fold or duplicate channels to the delivery layout."""
    import numpy as np

    current = waveform.shape[0]
    if current == channels:
        return waveform
    if channels == 1:
        return np.mean(waveform, axis=0, keepdims=True)
    if current == 1:
        return np.repeat(waveform, channels, axis=0)
    # More channels than wanted: average the surplus into the last target channel.
    head = waveform[: channels - 1]
    tail = np.mean(waveform[channels - 1:], axis=0, keepdims=True)
    return np.concatenate([head, tail], axis=0)


def write_music(
    music_result,
    *,
    target_sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = 2,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    peak_ceiling_dbtp: float = DEFAULT_TRUE_PEAK_CEILING_DBTP,
    check_loop: bool = True,
) -> dict[str, Any]:
    """
    Normalize a music model's output into a delivery-ready bed.

    Steps, in order: coerce -> resample -> channel layout -> measure loudness ->
    apply the gain that reaches `target_lufs` -> back the gain off if it would
    breach `peak_ceiling_dbtp` -> re-measure -> measure the loop seam.

    Args:
        music_result: Model output dict with `waveform` and `sample_rate`.
        target_sample_rate: Delivery rate.
        channels: Delivery channel count.
        target_lufs: Integrated loudness target.
        peak_ceiling_dbtp: True-peak ceiling, in dBTP.
        check_loop: Measure loop-seam quality. Costs two windowed RMS passes.

    Returns:
        `{"waveform": np.ndarray, "sample_rate": int, "info": {...}}` where `info`
        carries the measured loudness/peak/seam figures plus what was adjusted.

    Raises:
        ValueError: the model returned empty or unusable audio.
    """
    import numpy as np

    waveform, source_rate = coerce_waveform(music_result)
    waveform = resample(waveform, source_rate, target_sample_rate)
    waveform = to_channels(waveform, channels)

    measured_before = measure_loudness.integrated_loudness(waveform, target_sample_rate)
    requested_gain_db = measure_loudness.to_lufs_offset(measured_before, target_lufs)

    # Apply the loudness gain, then verify the ceiling on the *result* rather than
    # assuming the offset was safe.
    peak_before = measure_loudness.true_peak(waveform, target_sample_rate)
    gain_db = requested_gain_db
    applied = waveform * _db_to_linear(gain_db)
    peak_after = measure_loudness.true_peak(applied, target_sample_rate)
    ceiling = _db_to_linear(peak_ceiling_dbtp)
    limited = False
    if peak_after > ceiling > 0.0:
        # Back off by exactly the overshoot so the ceiling holds. This trades a
        # little loudness for a guarantee, and the report says so.
        correction_db = _linear_to_db(ceiling / peak_after)
        gain_db += correction_db
        applied = waveform * _db_to_linear(gain_db)
        peak_after = measure_loudness.true_peak(applied, target_sample_rate)
        limited = True

    loudness_after = measure_loudness.integrated_loudness(applied, target_sample_rate)
    final = np.clip(applied, -1.0, 1.0)

    info: dict[str, Any] = {
        "sample_rate": int(target_sample_rate),
        "source_sample_rate": int(source_rate),
        "channels": int(channels),
        "duration_sec": round(float(final.shape[-1] / target_sample_rate), 4),
        "target_lufs": round(float(target_lufs), 4),
        "loudness_lufs_before": measured_before,
        "loudness_lufs": loudness_after,
        "loudness_error_lu": (
            round(float(loudness_after) - target_lufs, 4) if loudness_after is not None else None
        ),
        "requested_gain_db": requested_gain_db,
        "applied_gain_db": round(gain_db, 6),
        "peak_ceiling_dbtp": round(float(peak_ceiling_dbtp), 4),
        "sample_peak": measure_loudness.sample_peak(final),
        "true_peak": peak_after,
        "true_peak_dbtp": round(_linear_to_db(peak_after), 4),
        "peak_limited": limited,
        "clip_sample_count": int(np.sum(np.abs(applied) > 1.0)),
    }
    if check_loop:
        info.update({
            "loop_seam_ratio": _loop_seams.seam_ratio(final, target_sample_rate),
            "loop_boundary_rms": _loop_seams.boundary_rms(final, target_sample_rate),
            "loop_seam_step": _loop_seams.seam_step(final),
            "loop_seamless": _loop_seams.is_seamless(final, target_sample_rate),
            "suggested_loop_trim_samples": _loop_seams.best_loop_offset(final, target_sample_rate),
        })
    return {"waveform": final, "sample_rate": int(target_sample_rate), "info": info}


__all__ = [
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_TARGET_LUFS",
    "DEFAULT_TRUE_PEAK_CEILING_DBTP",
    "coerce_waveform",
    "resample",
    "to_channels",
    "write_music",
]
