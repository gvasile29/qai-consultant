"""Skipped executions must not count toward a test's mean duration.

Found in a 2026-12 MCP e2e pass: a test with runs (skip 0s, 0.9s, 0.95s)
reported mean 0.62s instead of 0.925s.
"""
from qai_consultant.core.results_core import analyze, parse_results_csv

_CSV = """test_name,classname,status,run_id,duration_ms
guest_flow,checkout,skip,b1,0
guest_flow,checkout,pass,b2,900
guest_flow,checkout,pass,b3,950
always_skipped,checkout,skip,b1,0
always_skipped,checkout,skip,b2,0
login,auth,pass,b1,100
"""


def _slowest():
    return {s["test"]: s for s in analyze(parse_results_csv(_CSV)).slowest}


def test_mean_excludes_skipped_execution():
    entry = _slowest()["checkout::guest_flow"]
    assert entry["mean_s"] == 0.925
    assert entry["max_s"] == 0.95


def test_test_skipped_in_every_run_has_no_duration_entry():
    assert "checkout::always_skipped" not in _slowest()


def test_skipped_tests_still_reported_as_skipped():
    skipped = {s["test"] for s in analyze(parse_results_csv(_CSV)).skipped}
    assert {"checkout::guest_flow", "checkout::always_skipped"} <= skipped
