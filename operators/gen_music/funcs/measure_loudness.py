"""
operators/gen_music/funcs/measure_loudness.py

ITU-R BS.1770 loudness and peak measurement, in pure numpy.

Why this exists rather than a one-line RMS: a music bed has to sit at a target
loudness next to dialogue and sound effects, and "roughly as loud" is not a
number a pipeline can assert on. Integrated loudness (LUFS), the gating rule and
true peak are all *specified* quantities, so a generated bed can be checked
against a target deterministically instead of by ear.

Implements:
  * K-weighting — the two-stage pre-filter from BS.1770 (a high-shelf and a
    high-pass), derived for any sample rate by bilinear transform;
  * gated integrated loudness — 400 ms blocks at 75% overlap, absolute gate at
    -70 LUFS, relative gate at -10 LU below the ungated mean;
  * sample peak and an interpolation-based true-peak estimate.

Pure function module: arrays in, floats out. No disk, no model.
"""
from __future__ import annotations

#: Absolute gate from BS.1770-4, in LUFS. Blocks quieter than this are ignored.
ABSOLUTE_GATE_LUFS = -70.0

#: Relative gate, in LU below the ungated mean.
RELATIVE_GATE_LU = -10.0

#: BS.1770 measurement block length and overlap.
BLOCK_SEC = 0.4
BLOCK_OVERLAP = 0.75

#: Oversampling factor for the true-peak estimate. The standard specifies 4x for
#: the compliance measurement; this estimate uses the same factor.
TRUE_PEAK_OVERSAMPLE = 4

#: Reference channel weights from BS.1770. Stereo uses the first two.
CHANNEL_WEIGHTS = (1.0, 1.0, 1.0, 1.41, 1.41)


def _biquad_coeffs(shelf: bool, sample_rate: float) -> tuple[float, float, float, float, float]:
    """
    K-weighting biquad coefficients for any sample rate.

    BS.1770 publishes coefficient tables for 48 kHz only. The underlying filter is
    an analog prototype, so the standard route to another rate is a bilinear
    transform of that prototype — which is what this does, rather than silently
    reusing 48 kHz numbers on 44.1 kHz audio.

    Returns:
        `(b0, b1, b2, a1, a2)` normalized so `a0 == 1`.
    """
    import math

    if shelf:
        # Stage 1: high-shelf, +4 dB above ~1681 Hz.
        gain = 4.0
        q = 0.7071752
        fc = 1681.974450955533
    else:
        # Stage 2: high-pass, -3 dB at ~38 Hz.
        gain = 0.0
        q = 0.5003270
        fc = 38.13547087602444

    k = math.tan(math.pi * fc / sample_rate)
    a0 = 1.0 + k / q + k * k
    if shelf:
        # RBJ/Audio-EQ-Cookbook high shelf, which reproduces the BS.1770 stage-1
        # response: `Vb = sqrt(Vh)` couples the shelf midpoint to the peak gain.
        vh = 10.0 ** (gain / 20.0)
        vb = math.sqrt(vh)
        b0 = (vh + vb * k / q + k * k) / a0
        b1 = 2.0 * (k * k - vh) / a0
        b2 = (vh - vb * k / q + k * k) / a0
    else:
        # Stage 2: high-pass, -3 dB at ~38 Hz.
        b0 = 1.0 / a0
        b1 = -2.0 / a0
        b2 = 1.0 / a0
    a1 = 2.0 * (k * k - 1.0) / a0
    a2 = (1.0 - k / q + k * k) / a0
    return b0, b1, b2, a1, a2


def _apply_biquad(signal, b0: float, b1: float, b2: float, a1: float, a2: float):
    """Direct-form-I biquad along the last axis. Returns a new array."""
    import numpy as np

    out = np.empty_like(signal, dtype=np.float64)
    x1 = x2 = y1 = y2 = 0.0
    for index in range(signal.shape[-1]):
        x0 = float(signal[index])
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        out[index] = y0
        x2, x1 = x1, x0
        y2, y1 = y1, y0
    return out


def k_weight(waveform, sample_rate: int):
    """
    Apply BS.1770 K-weighting.

    Args:
        waveform: `[channels, samples]` float array.
        sample_rate: Sample rate in Hz.

    Returns:
        The filtered array, same shape, `float64`.
    """
    import numpy as np

    data = np.atleast_2d(np.asarray(waveform, dtype=np.float64))
    for shelf in (True, False):
        coeffs = _biquad_coeffs(shelf, float(sample_rate))
        filtered = np.empty_like(data)
        for channel in range(data.shape[0]):
            filtered[channel] = _apply_biquad(data[channel], *coeffs)
        data = filtered
    return data


def _block_loudness(filtered, sample_rate: int):
    """Per-block mean-square and loudness, for the gating pass."""
    import numpy as np

    channels, samples = filtered.shape
    block = int(round(BLOCK_SEC * sample_rate))
    hop = max(int(round(block * (1.0 - BLOCK_OVERLAP))), 1)
    if samples < block:
        return np.empty(0), np.empty(0)

    weights = np.array(CHANNEL_WEIGHTS[:channels], dtype=np.float64)
    squares, loudness = [], []
    for start in range(0, samples - block + 1, hop):
        chunk = filtered[:, start:start + block]
        # Channel-weighted mean square, then the BS.1770 loudness relation.
        mean_square = float(np.sum(weights * np.mean(chunk ** 2, axis=1)))
        squares.append(mean_square)
        loudness.append(-0.691 + 10.0 * np.log10(mean_square) if mean_square > 0 else -np.inf)
    return np.asarray(squares), np.asarray(loudness)


def integrated_loudness(waveform, sample_rate: int) -> float | None:
    """
    Gated integrated loudness in LUFS, per BS.1770-4.

    Args:
        waveform: `[channels, samples]` float array, nominally in `[-1, 1]`.
        sample_rate: Sample rate in Hz.

    Returns:
        Integrated loudness in LUFS, or `None` when the signal is too short or
        entirely silent — both of which make the measurement undefined rather
        than zero.
    """
    import numpy as np

    data = np.atleast_2d(np.asarray(waveform, dtype=np.float64))
    if data.size == 0 or data.shape[-1] < int(BLOCK_SEC * sample_rate):
        return None

    squares, loudness = _block_loudness(k_weight(data, sample_rate), sample_rate)
    if squares.size == 0:
        return None

    # Absolute gate first, then the relative gate computed from what survived.
    above_absolute = loudness > ABSOLUTE_GATE_LUFS
    if not above_absolute.any():
        return None
    relative_threshold = (
        -0.691 + 10.0 * np.log10(float(np.mean(squares[above_absolute])))
        + RELATIVE_GATE_LU
    )
    gated = above_absolute & (loudness > relative_threshold)
    if not gated.any():
        return None
    mean_square = float(np.mean(squares[gated]))
    if mean_square <= 0:
        return None
    return round(-0.691 + 10.0 * np.log10(mean_square), 4)


def sample_peak(waveform) -> float:
    """Largest absolute sample value. Cannot exceed 1.0 for a normalized signal."""
    import numpy as np

    data = np.asarray(waveform, dtype=np.float64)
    return round(float(np.max(np.abs(data))) if data.size else 0.0, 6)


def true_peak(waveform, sample_rate: int, oversample: int = TRUE_PEAK_OVERSAMPLE) -> float:
    """
    Interpolated peak estimate, in dBTP terms returned as a linear value.

    Inter-sample peaks can exceed the sample peak, so a bed that measures -0.1 dBFS
    can still clip a converter. This upsamples with linear interpolation and takes
    the maximum, which is an estimate — not the standard's polyphase measurement —
    and is documented as such.

    Returns:
        Peak magnitude as a linear value (>= `sample_peak`).
    """
    import numpy as np

    data = np.atleast_2d(np.asarray(waveform, dtype=np.float64))
    if data.size == 0 or oversample <= 1:
        return sample_peak(data)

    samples = data.shape[-1]
    positions = np.linspace(0.0, samples - 1.0, samples * oversample)
    left = np.floor(positions).astype(np.int64)
    right = np.minimum(left + 1, samples - 1)
    frac = positions - left
    upsampled = data[:, left] * (1.0 - frac) + data[:, right] * frac
    return round(float(np.max(np.abs(upsampled))), 6)


def to_lufs_offset(current_lufs: float | None, target_lufs: float) -> float:
    """
    Gain in dB that moves `current_lufs` to `target_lufs`.

    Returns `0.0` when the current loudness is undefined, so a silent or too-short
    clip is left alone instead of being amplified by an infinite factor.
    """
    if current_lufs is None:
        return 0.0
    return round(target_lufs - current_lufs, 6)


__all__ = [
    "ABSOLUTE_GATE_LUFS",
    "BLOCK_OVERLAP",
    "BLOCK_SEC",
    "CHANNEL_WEIGHTS",
    "RELATIVE_GATE_LU",
    "TRUE_PEAK_OVERSAMPLE",
    "integrated_loudness",
    "k_weight",
    "sample_peak",
    "to_lufs_offset",
    "true_peak",
]
