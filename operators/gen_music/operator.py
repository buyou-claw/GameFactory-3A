"""
operators/gen_music/operator.py

GenMusicOperator — turns one music task into a delivery-ready looping bed, its
measurement report, and the metadata a game audio bus needs.

The operator is model-agnostic: inject any object implementing

    infer(prompt=..., duration_sec=..., seed=...) -> {"waveform": ..., "sample_rate": ...}

whose return shape matches the audio operator's, so a dialogue/SFX backend and a
music backend are interchangeable at this boundary.

What the operator owns beyond calling the model is the part a game actually
depends on: sample rate, channel layout, integrated loudness against a target, a
true-peak ceiling, and the loop-seam measurement. Those are settled before the
artifact exists.

Output layout — two modes, chosen by whether ``output_dir`` is given:
  * per-game (default):  test_data/outputs/<game_id>/<run_id>/assets/music/<task_id>/
  * flat (legacy):       <output_dir>/<task_id>.wav (+ _music.json)

Usage:
    from operators.gen_music.operator import GenMusicOperator

    operator = GenMusicOperator(music_model, run_id="default")
    result = operator.run({
        "game_id": "gameA_cyberpunk_shooter",
        "task_id": "combat_loop",
        "prompt": "Driving synth combat loop, 120 BPM, seamless.",
        "duration_sec": 30,
        "loop_required": True,
    })
    print(result["music_path"], result["loudness_lufs"])
"""
from __future__ import annotations

import json
import time
import wave
from pathlib import Path
from typing import Any, Optional

TASK_KIND = "music"

#: Fixed artifact filenames for per-game mode (`task_id` is already the directory).
MUSIC_FILENAME = "music.wav"
INFO_FILENAME = "music.json"
SCHEMA_VERSION = "gamefactory3a.music_info.v1"


class GenMusicOperator:
    """Generate one music bed with a model object supplied by ``run.py``."""

    def __init__(
        self,
        music_model: Optional[Any] = None,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        target_sample_rate: int = 48_000,
        channels: int = 2,
        target_lufs: float = -16.0,
        peak_ceiling_dbtp: float = -1.0,
    ):
        """
        Args:
            music_model: Backend exposing ``infer(prompt=..., duration_sec=..., seed=...)``.
                ``None`` is accepted so the operator can be constructed for
                inspection, but ``run()`` then raises — music has no deterministic
                fallback the way numeric design does.
            output_dir: Legacy flat output directory; ``None`` selects per-game layout.
            run_id: Run directory name used in per-game mode.
            default_game_id: Fallback when a task carries no game association.
            target_sample_rate / channels: Delivery format.
            target_lufs / peak_ceiling_dbtp: Mix targets the bed is normalized to.
        """
        self.music_model = music_model
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.target_sample_rate = int(target_sample_rate)
        self.channels = int(channels)
        self.target_lufs = float(target_lufs)
        self.peak_ceiling_dbtp = float(peak_ceiling_dbtp)
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Output mode resolution — the single place that branches on the mode
    # ------------------------------------------------------------------

    def _resolve_out_paths(self, inp: dict, task_id: str) -> tuple[str, Path, Path, Path]:
        if self.output_dir is not None:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            base = self.output_dir
            return game_id, base, base / f"{task_id}.wav", base / f"{task_id}_music.json"

        from pipeline.common import paths

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, task_dir / MUSIC_FILENAME, task_dir / INFO_FILENAME

    @staticmethod
    def _write_wav(path: Path, waveform, sample_rate: int) -> None:
        import numpy as np

        path.parent.mkdir(parents=True, exist_ok=True)
        pcm = (np.clip(np.asarray(waveform, dtype=np.float64), -1.0, 1.0) * 32767.0).round().astype("<i2")
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(int(pcm.shape[0]))
            handle.setsampwidth(2)
            handle.setframerate(int(sample_rate))
            handle.writeframes(pcm.T.reshape(-1).tobytes())

    def run(self, inp: dict) -> dict:
        """Generate exactly one music bed from a task dict."""
        from operators.gen_music.funcs.write_music import write_music

        if self.music_model is None:
            raise ValueError(
                "GenMusicOperator needs a music model. Unlike numeric design, a music "
                "bed cannot be derived from nothing: inject a backend exposing "
                "infer(prompt=..., duration_sec=..., seed=...) -> "
                "{'waveform': ..., 'sample_rate': ...}."
            )

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        seed = int(inp.get("seed", 42))
        game_id, task_dir, music_target, info_target = self._resolve_out_paths(inp, task_id)

        t0 = time.time()
        infer = getattr(self.music_model, "infer", None)
        if not callable(infer):
            raise TypeError(
                f"music_model must expose infer(...); got {type(self.music_model).__name__}."
            )
        raw = infer(
            prompt=str(inp.get("prompt", "")),
            duration_sec=inp.get("duration_sec"),
            seed=seed,
        )

        written = write_music(
            raw,
            target_sample_rate=int(inp.get("sample_rate", self.target_sample_rate)),
            channels=int(inp.get("channels", self.channels)),
            target_lufs=float(inp.get("target_lufs", self.target_lufs)),
            peak_ceiling_dbtp=float(inp.get("peak_ceiling_dbtp", self.peak_ceiling_dbtp)),
            check_loop=bool(inp.get("loop_required", True)),
        )
        elapsed = time.time() - t0

        waveform, sample_rate, info = written["waveform"], written["sample_rate"], written["info"]
        self._write_wav(music_target, waveform, sample_rate)

        loop_required = bool(inp.get("loop_required", True))
        record = {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id,
            "game_id": game_id or "_scratch",
            "run_id": self.run_id if self.output_dir is None else None,
            "prompt": str(inp.get("prompt", "")),
            "seed": seed,
            "loop_required": loop_required,
            "bpm": inp.get("bpm"),
            **info,
        }
        info_target.parent.mkdir(parents=True, exist_ok=True)
        info_target.write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        result = {
            "task_id": task_id,
            "music_path": str(music_target),
            "music_info_path": str(info_target),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "output_dir": str(task_dir),
            "schema_version": SCHEMA_VERSION,
            "sample_rate": sample_rate,
            "channels": int(waveform.shape[0]),
            "duration_sec": info.get("duration_sec"),
            "loudness_lufs": info.get("loudness_lufs"),
            "loudness_error_lu": info.get("loudness_error_lu"),
            "true_peak_dbtp": info.get("true_peak_dbtp"),
            "peak_limited": info.get("peak_limited"),
            "loop_seam_ratio": info.get("loop_seam_ratio"),
            "loop_seamless": info.get("loop_seamless"),
            "elapsed_sec": round(elapsed, 2),
            "model": type(self.music_model).__name__,
        }

        if self.output_dir is None:
            from pipeline.common import paths

            paths.write_task_meta(task_dir, {
                **result,
                "run_id": self.run_id,
                "measurement": info,
            })
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of music tasks sequentially."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """
        Score existing artifacts. Reads only — never regenerates.

        Raises nothing: `metrics.evaluate` reports failures as `0.0` metrics plus
        an `"error"` key.
        """
        from operators.gen_music.metrics import evaluate

        return evaluate(result, task)


__all__ = [
    "INFO_FILENAME",
    "MUSIC_FILENAME",
    "SCHEMA_VERSION",
    "TASK_KIND",
    "GenMusicOperator",
]
