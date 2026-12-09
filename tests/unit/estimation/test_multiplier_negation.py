"""Complexity multipliers must not fire on answers that deny the item.

Found in a 2026-12 MCP e2e pass: "not GDPR relevant" added +10% GDPR, "no
external integrations" added +12%, and a mature suite described as "no manual
regression left" got +20% greenfield automation.
"""
import pytest

from qai_consultant.core.dialogue import ProjectContext
from qai_consultant.core.effort_core import compute_estimation


def _names(compliance="GDPR", automation="some unit tests", risks="payment gateway outages"):
    ctx = ProjectContext(
        project_name="P", project_description="d", project_type="Web Application",
        tech_stack="x", methodology="Agile", timeline="6 months", team_qa_size="3",
        team_dev_size="6", known_risks=risks, existing_automation=automation,
        compliance_requirements=compliance,
    )
    return [name for name, _ in compute_estimation(ctx).multipliers]


@pytest.mark.parametrize("compliance", [
    "no compliance needed, not GDPR relevant",
    "No GDPR or PCI scope",
    "exempt from GDPR",
])
def test_denied_compliance_adds_nothing(compliance):
    names = _names(compliance=compliance)
    assert not any("compliance" in n for n in names), names


def test_mixed_compliance_keeps_only_affirmed_regime():
    names = _names(compliance="No HIPAA, but GDPR applies")
    assert "GDPR compliance" in names
    assert "HIPAA compliance" not in names


def test_negated_higher_asil_does_not_override_stated_one():
    names = _names(compliance="ISO 26262 ASIL B, not ASIL D")
    assert "ISO 26262 ASIL B requirement" in names
    assert "ISO 26262 ASIL D requirement" not in names


def test_affirmed_compliance_still_counts():
    names = _names(compliance="PCI DSS, GDPR")
    assert "PCI-DSS compliance" in names and "GDPR compliance" in names


@pytest.mark.parametrize("risks", ["no external integrations", "None, no third-party systems"])
def test_denied_integration_risk_adds_nothing(risks):
    assert "External integrations identified as risk" not in _names(risks=risks)


def test_affirmed_integration_risk_still_counts():
    names = _names(risks="Payment sandbox instability, legacy order service integration")
    assert "External integrations identified as risk" in names


@pytest.mark.parametrize("automation", [
    "Full Playwright and API suite, 85% coverage, no manual regression left",
    "No manual regression; full Cypress suite in CI",
    "N/A",
])
def test_mature_or_unknown_automation_is_not_greenfield(automation):
    assert not any("greenfield" in n for n in _names(automation=automation)), automation


@pytest.mark.parametrize("automation", [
    "None", "none", "Nothing", "Nothing yet", "no automation yet", "No existing automation",
    "No automation", "no", "Not yet", "greenfield", "We have no automated tests",
    "no tests at all", "tests are not automated",
])
def test_genuine_no_automation_is_greenfield(automation):
    assert any("greenfield" in n for n in _names(automation=automation)), automation


# A negation later in the clause must not cancel the item named before it
# (fresh-context review of the first fix, which dropped the whole clause).
@pytest.mark.parametrize("compliance, expected", [
    ("GDPR: personal data must not leave the EU", "GDPR compliance"),
    ("HIPAA - no PHI in logs", "HIPAA compliance"),
    ("PCI-DSS without storing card data", "PCI-DSS compliance"),
])
def test_negation_after_the_regime_keeps_it(compliance, expected):
    assert expected in _names(compliance=compliance)


@pytest.mark.parametrize("compliance", ["GDPR is not applicable", "GDPR: n/a", "HIPAA doesn't apply"])
def test_not_applicable_regime_adds_nothing(compliance):
    assert not any("compliance" in n for n in _names(compliance=compliance)), compliance


@pytest.mark.parametrize("risks", [
    "Third-party payment API may not respond in time",
    "External bank integration does not have a sandbox",
])
def test_negation_after_the_integration_keeps_it(risks):
    assert "External integrations identified as risk" in _names(risks=risks)


@pytest.mark.parametrize("automation", [
    "Not yet, we plan Playwright", "No, everything is manual", "No - all manual",
    "No unit or UI tests yet", "Manual only", "100% manual",
])
def test_more_genuine_no_automation_answers_are_greenfield(automation):
    names = _names(automation=automation)
    assert any("greenfield" in n for n in names), (automation, names)
    assert not any("Partial automation" in n for n in names), (automation, names)


# Second review pass: a negation must not erase an integration named later, an
# affirmed regime after "but"/"and" must survive, and partial automation with a
# named tool is not greenfield.
@pytest.mark.parametrize("risks", [
    "No sandbox for the external payment API",
    "No test environment for the third-party integration",
    "Can't mock the external KYC service",
])
def test_integration_named_after_a_negation_counts(risks):
    assert "External integrations identified as risk" in _names(risks=risks)


@pytest.mark.parametrize("compliance", ["HIPAA is not applicable but GDPR is", "No HIPAA and GDPR applies"])
def test_affirmed_regime_after_denied_one_counts(compliance):
    names = _names(compliance=compliance)
    assert "GDPR compliance" in names and "HIPAA compliance" not in names, names


@pytest.mark.parametrize("automation", [
    "No UI tests yet, but 2000 unit tests run in CI",
    "No e2e tests; Playwright smoke and unit tests in CI",
    "Only manual exploratory testing on top of a Cypress suite",
])
def test_partial_automation_with_named_tooling_is_not_greenfield(automation):
    assert not any("greenfield" in n for n in _names(automation=automation)), automation
