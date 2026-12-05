import json

import pytest

from scripts.python.operations_visual_evidence import (
    MANIFEST,
    VisualEvidenceError,
    build,
    validate,
)


def test_committed_visual_evidence_matches_exact_sources_and_captures():
    validate(json.loads(MANIFEST.read_text(encoding="utf-8")))
    assert len(build()["screenshots"]) == 35


def test_source_or_capture_drift_is_rejected():
    value = build()
    value["sources"][next(iter(value["sources"]))] = "0" * 64
    with pytest.raises(VisualEvidenceError, match="exact sources"):
        validate(value)


# These exact dimensions were reviewed for individual named native captures.
_COMPACT_CAPTURES = {
    "operations-center-chromium-compact-chromium-compact-linux.png",
    "operations-center-empty-chromium-compact-linux.png",
    "operations-center-error-chromium-compact-linux.png",
    "operations-center-partial-chromium-compact-linux.png",
    "operations-center-read-only-chromium-compact-linux.png",
    "operations-center-reauth-chromium-compact-linux.png",
}
_EXACT_CAPTURE_DIMENSIONS = {
    **{name: (320, 568) for name in _COMPACT_CAPTURES},
    "operations-center-chromium-landscape-touch-chromium-landscape-touch-linux.png": (844, 390),
    "operations-center-chromium-large-text-chromium-large-text-linux.png": (1280, 6341),
}


def assert_capture_dimensions(name, width, height):
    assert 300 <= width <= 2560
    assert width * height <= 2560 * 5000
    if name in _EXACT_CAPTURE_DIMENSIONS:
        assert (width, height) == _EXACT_CAPTURE_DIMENSIONS[name]
    else:
        assert 600 <= height <= 5000


def test_all_captures_are_nonempty_pngs_with_bounded_dimensions():
    for name, item in build()["screenshots"].items():
        assert_capture_dimensions(name, *item["pixels"])
        assert len(item["sha256"]) == 64


@pytest.mark.parametrize("name,width,height", [
    ("operations-center-chromium-desktop-chromium-desktop-linux.png", 1280, 5001),
    ("operations-center-chromium-large-text-chromium-large-text-linux.png", 1280, 6001),
    ("operations-center-chromium-large-text-chromium-large-text-linux.png", 2560, 6000),
])
def test_oversized_captures_remain_rejected(name, width, height):
    with pytest.raises(AssertionError):
        assert_capture_dimensions(name, width, height)



@pytest.mark.parametrize("name,width,height", [
    ("operations-center-empty-chromium-compact-linux.png", 320, 567),
    ("operations-center-chromium-landscape-touch-chromium-landscape-touch-linux.png", 844, 389),
    ("operations-center-chromium-desktop-chromium-desktop-linux.png", 320, 568),
    ("operations-center-chromium-large-text-chromium-large-text-linux.png", 1280, 6342),
])
def test_reviewed_viewport_exceptions_cannot_allow_different_geometry(name, width, height):
    with pytest.raises(AssertionError):
        assert_capture_dimensions(name, width, height)
