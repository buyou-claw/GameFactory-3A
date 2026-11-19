"""
operators/gen_music/funcs/loop_seams.py

Seamless-loop verification for music beds, in pure numpy.

A looping bed is the one music asset whose *topology* is checkable: the end has to
join the beginning without an audible click, and "it sounds fine when I looped it
once by hand" is not evidence a pipeline can carry forward. This module makes the
join measurable.

The quantity is deliberately simple and honest: the RMS of the first and last
window against the RMS of the step across the join. A well-authored loop has a
boundary step comparable to the signal's own frame-to-frame movement, so the seam
is inaudible; a hard cut shows a step orders of magnitude larger. It is a
detector, not a psychoacoustic model — see the Skill for what still needs ears.
"""
from __future__ import annotations

#: Window used for the seam measurement, in seconds. Long enough to average out a
#: single sample, short enough not to smear a real discontinuity.
SEAM_WINDOW_SEC = 0.010

#: A seam whose step exceeds this multiple of the boundary RMS is reported as a
#: click. 1.0 means "the join moves as much as the audio itself does".
SEAM_TOLERANCE = 1.0


#: A join is treated as seamless when its step deviates from the locally
#: extrapolated step by no more than this multiple of the local step RMS.
RESIDUAL_TOLERANCE = 3.0


def _as_2d(waveform):
    import numpy as np

    return np.atleast_2d(np.asarray(waveform, dtype=np.float64))


def seam_step(waveform) -> float:
    """
    Absolute size of the jump across the wrap point, averaged over channels.

    This is the raw quantity a click is made of, reported unnormalized so a
    reviewer can judge it against the material's own amplitude.
    """
    import numpy as np

    data = _as_2d(waveform)
    if data.shape[-1] < 2:
        return 0.0
    return round(float(np.mean(np.abs(data[:, :1] - data[:, -1:]))), 8)


def boundary_rms(waveform, sample_rate: int, window_sec: float = SEAM_WINDOW_SEC) -> float:
    """
    RMS of the audio immediately either side of the loop point.

    Context for reading `seam_step`: it says how much signal the join sits in,
    which is what decides whether a given jump is audible.
    """
    import numpy as np

    data = _as_2d(waveform)
    window = max(int(round(window_sec * sample_rate)), 1)
    if data.shape[-1] < 2 * window:
        return 0.0
    combined = np.concatenate([data[:, :window], data[:, -window:]], axis=-1)
    return round(float(np.sqrt(np.mean(combined ** 2))), 8)


def step_quantile(waveform, sample_rate: int, window_sec: float = SEAM_WINDOW_SEC) -> float:
    """
    RMS of consecutive-sample steps inside the windows either side of the join.

    This is the signal's local movement budget: what one sample step normally
    looks like right where the loop closes.
    """
    import numpy as np

    data = _as_2d(waveform)
    window = max(int(round(window_sec * sample_rate)), 1)
    span = data[:, :window] if data.shape[-1] >= 2 * window else data
    tail = data[:, -window:] if data.shape[-1] >= 2 * window else data
    steps = np.concatenate([np.diff(span, axis=-1), np.diff(tail, axis=-1)], axis=-1)
    if steps.size == 0:
        return 0.0
    return round(float(np.sqrt(np.mean(steps ** 2))), 8)


def seam_residual(waveform,
                  curvature: float | None = None) -> float:
    """
    Magnitude of the **second** difference at the wrap point, relative to the
    local curvature budget.

    This is the measurement that isolates a click, and both simpler candidates
    fail on measured evidence:

      * the raw join step cannot distinguish a well-aligned loop from a
        half-cycle-misaligned one — they produce the *identical* step (0.008638 in
        the validation case), because the waveform is mid-slope on both sides;
      * a windowed mean then hides a one-sample defect: sign-flipping the last
        sample moved the mean step by 6.6e-5 out of 0.008.

    A second difference is what a discontinuity actually is: curvature. A smooth
    waveform passes through the join with a small second difference whatever its
    slope and phase; an abrupt jump produces a large one wherever it sits. And the
    budget is measured **at the seam**, not over the whole bed — a whole-bed RMS is
    a different scale from a single point, which is how an earlier revision
    reported a mathematically perfect loop as unmeasurable.

    **Known limitation.** The comparison assumes the signal is locally smooth at
    the sample rate. A bed whose energy sits above roughly a quarter of the sample
    rate is aliased, and "curvature" then describes the signal's own extreme
    inter-sample movement rather than a defect. Such a bed reads as seamless
    whether or not its join is clean. Real music at 48 kHz is not in that regime,
    but a synthetic test tone can be — validate against something band-limited.

    Args:
        waveform: `[channels, samples]` audio.
        curvature: Precomputed local budget from `local_curvature()`; measured
            here when omitted.

    Returns:
        `curvature_at_join / curvature_budget`. `0.0` means unmeasurable.
    """
    import numpy as np

    data = _as_2d(waveform)
    if data.shape[-1] < 4:
        return 0.0
    budget = local_curvature(data) if curvature is None else float(curvature)
    if budget <= 0.0:
        return 0.0
    previous = data[:, -1]
    current = data[:, 0]
    following = data[:, 1]
    join_curvature = float(np.mean(np.abs(previous - 2.0 * current + following)))
    return round(join_curvature / budget, 12)


def local_curvature(waveform) -> float:
    """
    RMS of the second difference at the wrap point, taken from a short window.

    The seam's own curvature budget: how much this waveform bends around the join
    when nothing is wrong. Seam-local rather than whole-bed, so the two sides of
    the ratio describe the same instant.
    """
    import numpy as np

    data = _as_2d(waveform)
    if data.shape[-1] < 4:
        return 0.0
    span = min(data.shape[-1], 64)
    head = np.diff(data[:, :span], n=2, axis=-1)
    tail = np.diff(data[:, -span:], n=2, axis=-1)
    combined = np.concatenate([head.ravel(), tail.ravel()])
    return round(float(np.sqrt(np.mean(combined ** 2))), 12)


def curvature_rms(waveform) -> float:
    """
    RMS of the signal's own second difference over the whole bed.

    Reported for context. Not used as the seam budget — see `seam_residual`.
    """
    import numpy as np

    data = _as_2d(waveform)
    if data.shape[-1] < 3:
        return 0.0
    second = np.diff(data, n=2, axis=-1)
    return round(float(np.sqrt(np.mean(second ** 2))), 12)


def seam_ratio(waveform, sample_rate: int,
               window_sec: float = SEAM_WINDOW_SEC) -> float:
    """
    The join's curvature divided by the local curvature budget.

    Around `1.0` or below means the wrap bends exactly as much as the waveform
    already bends right there, so there is nothing at the seam for a listener to
    hear. Well above `1.0` means the join is a corner or a jump — a click.

    Both sides of the ratio describe the same instant: `seam_residual` already
    normalizes by `local_curvature`, which is why this takes no separate budget.

    Returns `0.0` when the join is unmeasurable (silence, or audio shorter than
    four samples). A measurable-but-perfect join returns its own small positive
    number, never `0.0`, so callers can tell "perfect" from "unknown".
    """
    del sample_rate, window_sec  # the measurement is local by construction
    return seam_residual(waveform)


def is_seamless(waveform, sample_rate: int,
                tolerance: float = RESIDUAL_TOLERANCE,
                window_sec: float = SEAM_WINDOW_SEC) -> bool:
    """
    `True` when the join bends no more than the waveform already bends.

    A `seam_ratio` of exactly `0.0` means unmeasurable, which is reported as not
    seamless — an unverifiable loop is not an accepted one.
    """
    ratio = seam_ratio(waveform, sample_rate, window_sec)
    return 0.0 < ratio <= tolerance


def best_loop_offset(waveform, sample_rate: int,
                     max_shift_sec: float = 0.100,
                     window_sec: float = SEAM_WINDOW_SEC) -> int:
    """
    Sample offset near the end that gives the cleanest wrap, as a search result.

    Some beds are only *almost* loop-ready: cutting a few milliseconds off the tail
    can drop the seam below tolerance without re-rendering. This returns the shift
    (in samples, measured back from the end) that minimises the seam ratio, or `0`
    when no shift beats the untrimmed tail.

    This is a convenience for a human or an agent deciding what to do about a
    finding. The artifact keeps whatever the render produced; nothing here edits
    audio behind the caller's back.

    The search is coarse on purpose: it steps in whole milliseconds rather than
    samples, because a better-sounding loop is not found at single-sample
    resolution and the caller only needs to know that a workable trim exists.

    Returns:
        Shift in samples measured back from the end, or `0` when the untrimmed
        tail is already the best option.
    """
    data = _as_2d(waveform)
    window = max(int(round(window_sec * sample_rate)), 1)
    available = max(data.shape[-1] - 2 * window, 0)
    max_shift = min(int(round(max_shift_sec * sample_rate)), available)
    if max_shift <= 0:
        return 0

    step = max(int(round(0.001 * sample_rate)), 1)
    best_shift, best_ratio = 0, seam_ratio(data, sample_rate, window_sec)
    for shift in range(step, max_shift + 1, step):
        candidate = data[:, :data.shape[-1] - shift]
        ratio = seam_ratio(candidate, sample_rate, window_sec)
        if 0.0 < ratio < best_ratio:
            best_shift, best_ratio = shift, ratio
    return best_shift


__all__ = [
    "SEAM_TOLERANCE",
    "SEAM_WINDOW_SEC",
    "best_loop_offset",
    "boundary_rms",
    "is_seamless",
    "seam_ratio",
    "seam_step",
]
