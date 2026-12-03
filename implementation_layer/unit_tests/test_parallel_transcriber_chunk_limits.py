"""GPT-4o chunk durations must stay inside the API's per-request duration limit."""

from __future__ import annotations

from pathlib import Path

import pytest

from gaik.software_components.parallel_transcriber.config import TranscriptionConfig
from gaik.software_components.parallel_transcriber.ffmpeg import compute_chunk_specs
from gaik.software_components.parallel_transcriber.pipeline import (
    _GPT4O_API_DURATION_LIMIT_SECONDS,
    _MAX_GPT4O_DURATION_SECONDS,
)


def _gpt4o_chunk_minutes(cfg: TranscriptionConfig) -> int:
    """Mirror of the cap the pipeline applies when picking GPT-4o chunk length."""
    budget_seconds = _GPT4O_API_DURATION_LIMIT_SECONDS - 2 * cfg.chunk_overlap_seconds
    return max(1, min(cfg.gpt4o_chunk_duration_minutes, int(budget_seconds // 60)))


def test_single_pass_ceiling_stays_under_the_api_limit():
    assert _MAX_GPT4O_DURATION_SECONDS < _GPT4O_API_DURATION_LIMIT_SECONDS


@pytest.mark.parametrize("overlap_seconds", [0.0, 15.0, 30.0, 60.0])
@pytest.mark.parametrize("total_duration", [2760.0, 4140.0, 7200.0, 21_600.0])
def test_no_chunk_exceeds_the_api_limit(
    tmp_path: Path, total_duration: float, overlap_seconds: float
):
    """Regression: a middle chunk carries the overlap on *both* sides.

    With the previous 23-minute chunk and a 15 s overlap that came to
    15 + 1380 + 15 = 1410 s per middle chunk, so every recording longer than
    ~46 min failed with
    ``audio duration ... is longer than 1400 seconds``.
    """
    cfg = TranscriptionConfig(chunk_overlap_seconds=overlap_seconds)

    specs = compute_chunk_specs(
        total_duration=total_duration,
        chunk_duration_minutes=_gpt4o_chunk_minutes(cfg),
        overlap_seconds=overlap_seconds,
        output_dir=tmp_path,
        file_stem="recording",
    )

    assert specs
    assert max(spec.duration for spec in specs) <= _GPT4O_API_DURATION_LIMIT_SECONDS


@pytest.mark.parametrize(
    ("total_duration", "overlap_seconds"),
    [
        (123.0, 0.0),  # a 3 s tail with no overlap
        (124.9, 0.0),
        (122.5, 2.0),  # 4.5 s with the overlap, 0.5 s of it in no other chunk
        (124.0, 4.9),
        (60.5, 0.0),  # under a second past the last whole chunk
        (1380.5, 0.0),
    ],
)
def test_a_short_tail_is_not_dropped_with_a_small_overlap(
    tmp_path: Path, total_duration: float, overlap_seconds: float
):
    """#319: a tail chunk under 5 s was skipped, and with an overlap under 5 s the
    previous chunk did not hold all of its audio, so up to 5 s at the end were lost."""
    minutes = 23 if total_duration > 1000 else 1
    specs = compute_chunk_specs(total_duration, minutes, overlap_seconds, tmp_path, "rec")

    last = specs[-1]
    assert last.actual_start + last.duration == pytest.approx(total_duration)
    assert last.is_last and last.overlap_end == 0
    assert [spec.is_last for spec in specs[:-1]] == [False] * (len(specs) - 1)
    for before, after in zip(specs, specs[1:], strict=False):
        assert after.actual_start <= before.actual_start + before.duration
    assert all(spec.duration >= 5.0 for spec in specs)


@pytest.mark.parametrize("overlap_seconds", [0.0, 1.0, 2.5, 4.9])
@pytest.mark.parametrize("tail_seconds", [0.3, 2.0, 4.9])
def test_a_merged_tail_keeps_the_chunk_under_the_api_limit(
    tmp_path: Path, overlap_seconds: float, tail_seconds: float
):
    cfg = TranscriptionConfig(chunk_overlap_seconds=overlap_seconds)
    minutes = _gpt4o_chunk_minutes(cfg)
    total_duration = 3 * minutes * 60 + tail_seconds

    specs = compute_chunk_specs(total_duration, minutes, overlap_seconds, tmp_path, "rec")

    assert specs[-1].actual_start + specs[-1].duration == pytest.approx(total_duration)
    assert max(spec.duration for spec in specs) <= _GPT4O_API_DURATION_LIMIT_SECONDS


def test_a_tail_the_overlap_already_holds_adds_no_chunk(tmp_path: Path):
    # The second chunk (45 s on) reaches the end at 120.5 s through its end overlap:
    # a third chunk would only repeat that half second.
    specs = compute_chunk_specs(120.5, 1, 15.0, tmp_path, "rec")

    assert [(s.actual_start, s.actual_start + s.duration) for s in specs] == [
        (0, 75.0),
        (45.0, 120.5),
    ]
    assert specs[-1].is_last and specs[-1].overlap_end == 0


@pytest.mark.parametrize("overlap_seconds", [-0.5, -15.0, float("nan"), float("inf")])
def test_an_overlap_below_zero_is_refused(monkeypatch, overlap_seconds: float):
    # -15 s would start each chunk 15 s after the one before it ended: those 15 s
    # were never transcribed.
    with pytest.raises(ValueError, match="chunk_overlap_seconds"):
        TranscriptionConfig(chunk_overlap_seconds=overlap_seconds)

    monkeypatch.setattr(
        "gaik.software_components.parallel_transcriber.config.load_env_file", lambda: None
    )
    monkeypatch.setenv("CHUNK_OVERLAP_SECONDS", str(overlap_seconds))
    with pytest.raises(ValueError, match="CHUNK_OVERLAP_SECONDS"):
        TranscriptionConfig.from_env()


def test_no_overlap_is_still_allowed():
    assert TranscriptionConfig(chunk_overlap_seconds=0).chunk_overlap_seconds == 0
