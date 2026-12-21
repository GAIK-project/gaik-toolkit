"""The data sets under data/: one folder per set (data/set_a, data/set_b, ...).

Each set holds source_fi/ (Finnish texts), ground_truth/ (reference translations) and
translation_results/<model>/ (one folder per model). All use the same file names.
"""

from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


def data_sets() -> dict[str, Path]:
    """Set label ("A", "B", ...) to its folder, in order."""
    return {
        folder.name.removeprefix("set_").upper(): folder
        for folder in sorted(DATA.glob("set_*"))
        if folder.is_dir()
    }
