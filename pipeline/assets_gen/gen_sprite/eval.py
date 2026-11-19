"""
pipeline/assets_gen/gen_sprite/eval.py

Score sprite sheets that a previous ``run.py`` produced. Generates nothing and loads
no model — it resolves each sheet's artifacts, reads ``sprite.png`` and
``sprite.json``, and writes the scores to the run's ``eval/`` tree.

The gates quantify what a sheet can get wrong while every individual frame still
looks correct: a character that bobs between frames (`foot_line_ok`), a left/right
pair that is the same drawing (`mirror_pairs_ok`), a direction with fewer frames
than its siblings (`directions_complete`), and content cut off at its cell edge
(`edge_clipping_ok`). See ``operators/gen_sprite/metrics/``.

Usage, with EVAL=pipeline/assets_gen/gen_sprite/eval.py:

    python $EVAL --game gameA_fighting_arena_ue
    python $EVAL --game gameA_fighting_arena_ue --run-id baseline
    python $EVAL                                   # every game that has a sheet
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common.artifact_eval import run_eval_cli  # noqa: E402

TASK_KIND = "sprite"

#: Metrics worth showing on the CLI line, in reading order.
HIGHLIGHT = (
    "cell_size_ok", "directions_complete", "mirror_pairs_ok",
    "foot_line_ok", "edge_clipping_ok", "empty_frame_share",
)


if __name__ == "__main__":
    raise SystemExit(run_eval_cli(
        TASK_KIND, "operators.gen_sprite.metrics", __doc__, highlight=HIGHLIGHT,
    ))
