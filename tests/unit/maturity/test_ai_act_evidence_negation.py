"""EU AI Act readiness must not count a denied practice as evidence.

Found in a 2026-12 MCP e2e pass: a chatbot description listing only gaps
("no human oversight", "never been evaluated") scored 100 on five of the seven
Articles 9-15 checks because the check was a plain substring test.
"""
import pytest

from qai_consultant.core.maturity_core import _ai_act_evidence, assess_maturity

_GAPS_ONLY = (
    "Our chatbot uses a large language model. There is no human oversight, there is "
    "no logging, robustness has never been evaluated, and we lack any risk management "
    "process. We have no test plan and no test strategy. Defects are tracked informally "
    "in Slack. Testers are developers. There is no test environment; we test in "
    "production. Nobody does performance or security testing. Training data quality "
    "has not been checked."
)


def test_description_listing_only_gaps_scores_zero_on_every_article():
    result = assess_maturity(_GAPS_ONLY)
    assert result.ai_act_relevant
    assert result.ai_act_dimension_scores == {k: 0 for k in result.ai_act_dimension_scores}


def test_gap_after_keyword_is_not_evidence():
    text = (
        "Our credit-scoring platform uses a machine learning model to approve loans. "
        "We have a test strategy and test plans, defects are tracked in Jira and the "
        "test team reports a weekly pass rate. Model training data is not versioned "
        "and we have no bias testing."
    )
    assert assess_maturity(text).ai_act_dimension_scores["data_governance"] == 0


@pytest.mark.parametrize("text", [
    "there is no human oversight of decisions",
    "we lack human oversight today",
    "human oversight has not been designed yet",
    "operators cannot override the model",
    "robustness has never been evaluated",
    "training data isn't documented",
])
def test_negated_mentions(text):
    keyword = next(k for k in ("human oversight", "override", "robustness", "training data") if k in text)
    assert not _ai_act_evidence(text, keyword)


@pytest.mark.parametrize("text, keyword", [
    ("loan officers provide human oversight and can override every decision", "human oversight"),
    ("loan officers provide human oversight and can override every decision", "override"),
    # a negation in an earlier sentence must not leak into the next one
    ("we have no test plan. human oversight is done by two reviewers", "human oversight"),
    ("robustness, not speed, is our main accuracy metric", "robustness"),
    ("training data is versioned in dvc and reviewed for bias", "training data"),
])
def test_affirmed_mentions_still_count(text, keyword):
    assert _ai_act_evidence(text, keyword)


def test_affirmative_description_keeps_its_scores():
    text = (
        "The underwriting system uses an ML model. Our QA team keeps a test strategy and "
        "a test plan per release. We run a risk management system reviewed every sprint, "
        "training data is versioned and checked for dataset bias, every prediction goes "
        "to an audit log, and human oversight lets a loan officer override any decision. "
        "Robustness and adversarial tests run before each model release."
    )
    scores = assess_maturity(text).ai_act_dimension_scores
    for article in ("risk_management", "data_governance", "record_keeping",
                    "human_oversight", "accuracy_robustness_security"):
        assert scores[article] == 100, article


# A negation in another clause must not cancel the keyword (fresh-context
# review of the first fix).
@pytest.mark.parametrize("text, keyword", [
    ("logging is enabled and we do not drop events", "logging"),
    ("human oversight is mandatory so the model never decides alone", "human oversight"),
    ("we test robustness and do not ship without it", "robustness"),
    ("no test plan yet, but we keep an audit log", "audit log"),
    ("no bias testing yet but human oversight covers every decision", "human oversight"),
])
def test_negation_in_another_clause_does_not_cancel(text, keyword):
    assert _ai_act_evidence(text, keyword)


def test_list_after_a_negator_stays_negated():
    assert not _ai_act_evidence("there is no human oversight, logging or robustness testing", "logging")


@pytest.mark.parametrize("text, keyword", [
    ("no model is deployed without human oversight", "human oversight"),
    ("we never ship a model without robustness tests", "robustness"),
])
def test_double_negative_affirms(text, keyword):
    assert _ai_act_evidence(text, keyword)
