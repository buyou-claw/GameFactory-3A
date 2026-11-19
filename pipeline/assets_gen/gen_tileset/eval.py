"""
pipeline/assets_gen/gen_tileset/eval.py

Score tile atlases that a previous ``run.py`` produced. Generates nothing and loads
no model — it resolves each atlas and ``tileset.json``, and writes the scores to the
run's ``eval/`` tree.

The gate that matters most is ``seam_ok``: a tile whose border stands out from its own
interior renders as a visible grid across the whole map, while every individual tile
still looks fine in isolation. It is applied only to atlases that declare themselves
``tileable``, because a decorative tile is *supposed* to have edges. The grid gates
(``grid_exact``, ``tiles_power_of_two``, ``atlas_power_of_two``) catch the shear that
makes a map drift. See ``operators/gen_tileset/metrics/``.

Usage, with EVAL=pipeline/assets_gen/gen_tileset/eval.py:

    python $EVAL --game gameB_forest_adventure_ue
    python $EVAL --game gameB_forest_adventure_ue --run-id baseline
    python $EVAL                                   # every game that has an atlas
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common.artifact_eval import run_eval_cli  # noqa: E402

TASK_KIND = "tileset"

#: Metrics worth showing on the CLI line, in reading order.
HIGHLIGHT = (
    "grid_exact", "tiles_power_of_two", "atlas_power_of_two",
    "seam_ok", "seam_gap", "duplicate_share", "empty_tile_share",
)


if __name__ == "__main__":
    raise SystemExit(run_eval_cli(
        TASK_KIND, "operators.gen_tileset.metrics", __doc__, highlight=HIGHLIGHT,
    ))
