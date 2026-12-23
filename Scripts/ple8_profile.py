"""Validate complete Basalt v1 Qwen4 expert rankings before selecting a startup profile."""
import struct
import sys
from pathlib import Path

LAYERS, EXPERTS = 40, 256
COUNT = LAYERS * EXPERTS
SIZE = 20 + 8 * COUNT


def validate_profile(path: Path) -> None:
    with path.open("rb") as f:
        data = f.read(SIZE + 1)
    if len(data) != SIZE or struct.unpack_from("<5I", data) != (1, LAYERS, EXPERTS, COUNT, COUNT):
        raise ValueError("expected a complete 40x256 v1 profile")
    ranks = struct.unpack_from(f"<{COUNT}i", data, 20 + 4 * COUNT)
    for rank, (layer, expert) in enumerate(struct.iter_unpack("<HH", data[20:20 + 4 * COUNT])):
        # The inverse table also rules out duplicate pairs.
        if layer >= LAYERS or expert >= EXPERTS or ranks[layer * EXPERTS + expert] != rank:
            raise ValueError(f"invalid expert or inverse rank at {rank}")


def select_profile(*paths: Path) -> Path:
    for path in paths:
        try:
            validate_profile(path)
        except (OSError, ValueError) as exc:
            print(f"[Vision-Tuned] skipping {path}: {exc}", file=sys.stderr, flush=True)
        else:
            print(f"[Vision-Tuned] loading {path}", flush=True)
            return path
    raise RuntimeError("No valid Vision-Tuned expert profile")
