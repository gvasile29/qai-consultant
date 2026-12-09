"""A combined "Entry and Exit Criteria" heading states entry criteria too.

Found in a 2026-12 MCP e2e pass: that heading produced "No explicit entry
criteria found." while the exit half was recognised.
"""
import pytest

from qai_consultant.core.review_core import _entry_exit_criteria


@pytest.mark.parametrize("heading", [
    "## Entry and Exit Criteria", "## Entry & Exit Criteria", "## Entry/Exit Criteria",
    "## Entry / Exit criteria", "## Entry Criteria",
])
def test_heading_variants_count_as_entry_criteria(heading):
    text = f"{heading}\nEntry: build green in CI. Exit: 90% requirements covered, no open critical defects."
    _, findings = _entry_exit_criteria(text, text.lower())
    assert not any(f.evidence == "entry criteria" for f in findings), heading


def test_missing_entry_criteria_is_still_reported():
    text = "## Exit Criteria\n90% of planned test cases executed."
    _, findings = _entry_exit_criteria(text, text.lower())
    assert any(f.evidence == "entry criteria" for f in findings)


def test_entry_point_wording_is_not_entry_criteria():
    text = "The API entry point is /v1. ## Exit Criteria\n95% pass rate."
    _, findings = _entry_exit_criteria(text, text.lower())
    assert any(f.evidence == "entry criteria" for f in findings)
