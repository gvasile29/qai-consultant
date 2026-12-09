"""
QAI Consultant — Deterministic QA Maturity Assessment Core (v3.5).

Dependency-free (stdlib only: re, dataclasses, typing) so this module is
importable from the MCP server path (no agent.py/Pinecone/Streamlit in its
import graph) and trivially unit-testable. Same input always yields the
same output — no LLM anywhere in this file.

Two independent rubrics:
  1. TMMi (always scored) — 10 process areas across Level 2 (Managed) and
     Level 3 (Defined), evidence-keyword checks per area. The indicative
     level (1-3) NEVER claims Level 4/5 — those require quantitative
     evidence (metrics programs, statistical process control) that a text
     description cannot substantiate. See
     knowledge_base/evaluation_audit/TMMi_Test_Maturity_Model.md's own
     "QAI Consultant Application" section, which forbids claiming or
     implying a certified TMMi level.
  2. EU AI Act readiness (conditional) — 7 checks mapped 1:1 to Articles
     9-15 (knowledge_base/standards/eu_ai_act/EU_AI_Act_Overview.md), only
     scored when the input signals an AI/ML system; otherwise omitted
     entirely rather than scored as a false 0.

Findings carry `citation_queries` (plain strings) rather than resolved
citations — the MCP layer resolves them via LocalIndex.search(), the
Streamlit/CLI layer via agent.retrieve_knowledge(); this module never
touches either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from qai_consultant.common.text_checks import detect_language, is_sentence_like

MIN_CONTENT_CHARS = 200
MAX_INPUT_CHARS = 500_000
TMMI_LEVEL_THRESHOLD = 60
STATUS_NOT_QA = "not_a_qa_description"

_DISCLAIMER = (
    "This is an informal indicative signal derived from a text description, "
    "not a certified TMMi appraisal — a real appraisal requires evidence "
    "and interviews reviewed by an accredited assessor, and levels cannot "
    "be skipped."
)

DETECTION_CAVEAT = (
    "Evidence detection is keyword-based (no LLM): it can under-score practices "
    "that are described in different words than the rubric expects, and cannot "
    "judge whether a stated practice is actually followed. Treat the level as a "
    "conversation starter, and read 'No evidence found' as 'not found in the "
    "wording provided', not 'absent'."
)

KEYWORD_LIST_WARNING = (
    "The input looks like a bare list of QA keywords rather than a description "
    "of how the team works. Fragments that are not full sentences were ignored "
    "as evidence (a keyword list is not evidence of practice). Describe what "
    "the team actually does, in sentences, for a meaningful result."
)

_AI_ACT_NOTE = (
    "Risk-tier classification (whether this system is legally 'high-risk' "
    "under the EU AI Act) is a determination this tool does not make — "
    "these checks apply if the project is high-risk, which the user/team "
    "must confirm independently."
)


@dataclass
class MaturityFinding:
    framework: str                 # "tmmi" | "eu_ai_act"
    dimension: str                 # process area / article key
    level: Optional[int]           # 2 or 3 for TMMi findings; None for AI Act
    severity: str                  # "critical" | "major" | "minor"
    message: str
    evidence: str
    citation_queries: list = field(default_factory=list)


@dataclass
class MaturityResult:
    # "ok" | "insufficient_content" | "not_a_qa_description"
    # (the last has indicative_tmmi_level 0 here; the MCP tool reports null)
    status: str
    indicative_tmmi_level: int         # 1-3, 0 if insufficient_content
    tmmi_dimension_scores: dict = field(default_factory=dict)
    ai_act_relevant: bool = False
    ai_act_dimension_scores: dict = field(default_factory=dict)
    ai_act_note: str = ""
    findings: list = field(default_factory=list)
    disclaimer: str = ""
    stats: dict = field(default_factory=dict)
    # F7: language heuristic (rubric is English-keyword based).
    language: str = "unknown"
    language_warning: str = ""
    score_reliable: bool = True
    # F22: set when the input looks like a keyword list rather than prose.
    keyword_list_warning: str = ""
    # F4: always present on scored results - detection is keyword-based.
    detection_caveat: str = ""


# ── Input hygiene (same convention as review_core.py, redefined locally —
# core modules stay independently dependency-free, no cross-import). ──────

_FRONT_MATTER_RE = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)
_AI_FOOTER_RE = re.compile(r"\n\n---\n\n\*.*AI-generated content.*\Z", re.DOTALL)


def _strip_front_matter_and_footer(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _FRONT_MATTER_RE.sub("", text, count=1)
    text = _AI_FOOTER_RE.sub("", text)
    return text.strip()


# ── TMMi Process Area Checks ──────────────────────────────────────────────

_REQ_ID_RE = re.compile(r"\b(?:REQ|US|STORY|JIRA)-?\d+\b|\b[A-Z]{2,10}-\d+\b")

def _nf_pattern(word: str) -> str:
    """Regex keyword (see 're:' in _keyword_present_without_negation) matching
    `word` in the same sentence as a testing verb or a 'non-functional' cue,
    in either order - catches 'performance, security and usability testing'
    and 'non-functional testing covers performance' which the fixed
    '<word> test' phrases missed. Whole-word on both sides."""
    t = r"(?:test|tests|testing|tested)"
    w = r"\b" + word + r"\b"
    return ("re:" + w + r"[^.\n]{0,60}\b" + t + r"\b"
            + r"|\b" + t + r"\b[^.\n]{0,40}" + w
            + r"|\bnon-?functional\b[^.\n]{0,80}" + w)



# level -> {area_key: [(check_name, keywords), ...]}
_TMMI_CHECKS = {
    2: {
        "test_policy_and_strategy": [
            ("policy_or_strategy_named", ["test policy", "test strategy", "testing strategy"]),
            ("objectives_stated", ["test objective", "testing objective", "quality objective"]),
            ("generic_approach", ["risk class", "risk-based", "generic test approach", "test approach"]),
        ],
        "test_planning": [
            ("test_plan_named", ["test plan"]),
            ("estimates_or_schedule", ["estimate", "schedule", "timeline", "effort"]),
            ("risk_based_prioritization", ["risk-based prioritization", "prioritized by risk", "risk-based testing"]),
        ],
        "test_monitoring_and_control": [
            ("progress_tracking", ["defect log", "defect tracking", "status report", "progress report",
                                    "defect triage", "triage of defects", "pass rate",
                                    "dashboard", "defect metrics", "test metrics", "weekly report",
                                    r"re:\bmonitor(?:ed|ing)\b[^.\n]{0,40}\b(?:weekly|daily|through|via|using|with)\b"]),
            ("corrective_action", ["corrective action", "tracked against plan", "monitored against the plan", "report status",
                                    "escalat", "deviations from the plan", "re-plan", "replan"]),
        ],
        "test_design_and_execution": [
            ("test_design_technique", ["test design technique", "test case design", "structured test design",
                                       "equivalence partitioning", "boundary value", "decision table",
                                       "state transition testing", "pairwise"]),
            ("entry_exit_criteria", ["entry criteria", "exit criteria", "entry/exit criteria"]),
        ],
        "test_environment": [
            ("environment_named", ["test environment", "staging environment"]),
            ("representative_of_production", ["representative of production", "production-like", "mirrors production"]),
        ],
    },
    3: {
        "test_organization": [
            ("independent_test_team", ["test team", "qa team", "independent test", "test organization", "test organisation",
                                       "test department", "dedicated test", "dedicated qa", "qa department"]),
            ("defined_roles", ["test manager", "test lead", "qa lead", "roles and responsibilities"]),
        ],
        "test_training_program": [
            ("training_program", ["training program", "training curriculum", "certification program",
                                  "istqb", "certified tester", "training plan"]),
            ("onboarding", ["onboarding", "skills development"]),
        ],
        "test_lifecycle_and_integration": [
            ("master_test_plan", ["master test plan", "test lifecycle"]),
            ("integrated_from_requirements", ["from the requirements phase", "integrated into the software lifecycle", "shift-left", "early test involvement"]),
        ],
        "non_functional_testing": [
            ("performance", ["performance test", "load test", "stress test", _nf_pattern("performance")]),
            ("security", ["security test", "penetration test", _nf_pattern("security")]),
            ("usability_or_reliability", ["usability test", "reliability test", "accessibility test",
                                          _nf_pattern("usability"), _nf_pattern("reliability"),
                                          _nf_pattern("accessibility")]),
        ],
        "peer_reviews": [
            ("review_type", ["code review", "peer review", "inspection", "walkthrough", "technical review"]),
            ("applied_to_requirements_or_design", ["requirements review", "design review",
                                                    r"re:\breviews?\b[^.\n]{0,40}\b(?:requirements?|design)\b"]),
        ],
    },
}

_TMMI_SEVERITY = {
    2: "major",   # Level 2 areas are foundational — a gap here is a major finding
    3: "minor",   # Level 3 gaps are expected until Level 2 is solid; upgraded below when relevant
}


_NEGATION_WINDOW_CHARS = 40  # generous enough to catch e.g. "nobody has ever written a test plan"
_NEGATORS = ("no ", "not ", "never", "without", "lack of", "n't ", "nobody", "none of")


def _keyword_present_without_negation(text: str, keyword: str) -> bool:
    """True if `keyword` occurs in `text` at least once without a negator
    (e.g. "no ", "not ", "never", "without", "lack of", "n't ", "nobody",
    "none of") immediately before it. A description that explicitly denies
    having something (e.g. "we have no test plan") must not score that
    keyword as evidence just because it appears as a substring."""
    pattern = keyword[3:] if keyword.startswith("re:") else re.escape(keyword)
    for match in re.finditer(pattern, text):
        window_start = max(0, match.start() - _NEGATION_WINDOW_CHARS)
        window = text[window_start:match.start()]
        if not any(neg in window for neg in _NEGATORS):
            return True
    return False


_TRACEABILITY_PHRASES = [
    "requirement traceability", "traceability from requirements",
    "traceable to requirements", "linked to requirements",
    "requirements to test cases", "traced to test cases", "traceability matrix",
]


def _requirement_traceability_signal(text: str, lower_text: str) -> bool:
    """True if requirement traceability is evidenced either by an explicit
    ticket-ID pattern (REQ-101, JIRA-42, ...) or by a prose description of
    the practice — a ticket-ID regex alone missed paraphrases like
    "traceability from requirements to test cases and defects" (found via
    live browser QA, not by any prompt requirement)."""
    if _REQ_ID_RE.search(text):
        return True
    return any(_keyword_present_without_negation(lower_text, phrase) for phrase in _TRACEABILITY_PHRASES)


def _score_area(lower_text: str, checks: list, req_id_present: Optional[bool]) -> tuple:
    """One process area's score + findings. `req_id_present` folds in the
    requirement-traceability signal for test_design_and_execution only —
    callers pass None for areas where it doesn't apply."""
    results = {}
    for name, keywords in checks:
        results[name] = any(_keyword_present_without_negation(lower_text, k) for k in keywords)
    if req_id_present is not None:
        results["requirement_traceability"] = req_id_present
    score = round(100 * sum(results.values()) / len(results)) if results else 0
    return score, results


def _score_tmmi(text: str, lower_text: str) -> tuple:
    """Returns (dimension_scores: dict, findings: list[MaturityFinding])."""
    scores = {}
    findings = []
    req_id_present = _requirement_traceability_signal(text, lower_text)

    for level, areas in _TMMI_CHECKS.items():
        for area_key, checks in areas.items():
            is_design_area = area_key == "test_design_and_execution"
            score, results = _score_area(
                lower_text, checks, req_id_present if is_design_area else None,
            )
            scores[area_key] = score
            for check_name, passed in results.items():
                if not passed:
                    label = area_key.replace("_", " ").title()
                    findings.append(MaturityFinding(
                        framework="tmmi",
                        dimension=area_key,
                        level=level,
                        severity=_TMMI_SEVERITY[level],
                        message=f"No evidence found for '{check_name.replace('_', ' ')}' "
                                f"in the {label} process area.",
                        evidence=check_name,
                        citation_queries=[f"TMMi {label} process area"],
                    ))
    return scores, findings


def _indicative_level(tmmi_scores: dict) -> int:
    """Cumulative, no-skip logic — see the TMMi KB doc's own no-skip rule.
    Never returns 4 or 5 (out of this rubric's evidentiary reach)."""
    level2_areas = [
        "test_policy_and_strategy", "test_planning", "test_monitoring_and_control",
        "test_design_and_execution", "test_environment",
    ]
    level3_areas = [
        "test_organization", "test_training_program", "test_lifecycle_and_integration",
        "non_functional_testing", "peer_reviews",
    ]
    level2_avg = sum(tmmi_scores[a] for a in level2_areas) / len(level2_areas)
    level3_avg = sum(tmmi_scores[a] for a in level3_areas) / len(level3_areas)

    if level2_avg < TMMI_LEVEL_THRESHOLD:
        return 1
    if level3_avg < TMMI_LEVEL_THRESHOLD:
        return 2
    return 3


# ── EU AI Act Articles 9-15 Readiness Checks ──────────────────────────────

_AI_RELEVANCE_RE = re.compile(
    r"\b(ai|artificial intelligence|machine learning|neural networks?|"
    r"llms?|large language models?|deep learning|generative ai|ml models?|ml)\b",
    re.IGNORECASE,
)

# Filler words allowed between a negator and an AI term ("do not currently use
# any ML"). A closed list on purpose: "Without human oversight our AI ..." must
# NOT count as a negated AI mention.
_NEG_FILLER = (
    r"use|uses|used|using|include|includes|included|contain|contains|rely|relies|on|"
    r"any|the|a|an|currently|yet|at|all|have|has|having|involve|involves|incorporate|"
    r"employ|employs|do|does|is|are|be|being|such|of|and|or|and/or|other|kind|kinds|"
    r"form|forms|type|types|component|components|technique|techniques|technology|"
    r"technologies|really|actually|even|ai|ml|llm|llms|machine|learning|"
    r"deep|neural|network|networks|artificial|intelligence|large|language|model|models|"
    r"generative|in|within|inside|our|this|that|product|system|solution|platform"
)
_NEGATED_BEFORE_RE = re.compile(
    r"(?:\bno|\bnot|\bnever|\bwithout|\bneither|\bnor|n't|\bzero|\bnone of|\bfree of|"
    r"\bavoid(?:s|ing)?)(?![a-z])"
    r"(?:[\s/,]+(?:" + _NEG_FILLER + r"))*[\s/,:\-]*$"
)
_NEGATED_AFTER_RE = re.compile(
    r"^[\s\-]?(?:free\b|[\s,]*(?:is|are|was|were)?\s*(?:not|never)\s+"
    r"(?:used|involved|included|part|applied|present|employed))"
)
_SENTENCE_START_RE = re.compile(r"[.!?;\n]")

# article -> (dimension_key, severity, keywords, citation_query)
_AI_ACT_CHECKS = [
    ("risk_management", "critical",
     ["risk management system", "risk management process", "continuous risk", "iterative risk"],
     "EU AI Act Article 9 risk management system"),
    ("data_governance", "major",
     ["training data", "data governance", "dataset bias", "data quality", "representative dataset"],
     "EU AI Act Article 10 data and data governance"),
    ("technical_documentation", "major",
     ["technical documentation", "annex iv", "validation report", "design specification"],
     "EU AI Act Article 11 technical documentation"),
    ("record_keeping", "major",
     ["logging", "audit log", "automatic logging", "record-keeping", "traceability of the system's operation"],
     "EU AI Act Article 12 record-keeping logging"),
    ("transparency_instructions", "major",
     ["instructions for use", "known limitations", "declared accuracy", "foreseeable misuse"],
     "EU AI Act Article 13 transparency instructions for deployers"),
    ("human_oversight", "critical",
     ["human oversight", "human-in-the-loop", "human in the loop", "override", "human intervention"],
     "EU AI Act Article 14 human oversight"),
    ("accuracy_robustness_security", "major",
     ["accuracy metric", "robustness", "adversarial", "data poisoning", "model drift"],
     "EU AI Act Article 15 accuracy robustness cybersecurity"),
]


def _is_ai_act_relevant(lower_text: str) -> bool:
    """True when at least one AI/ML mention is NOT negated. A description that
    only denies AI ("no machine learning is used", "AI-free", "does not use
    LLMs") must not switch the EU AI Act dimension on."""
    for match in _AI_RELEVANCE_RE.finditer(lower_text):
        # Only the last 80 characters of the clause are inspected, so a bounded window before the match is
        # enough; slicing the whole prefix per match was quadratic on texts with thousands of mentions.
        prefix = lower_text[max(0, match.start() - 120):match.start()]
        boundaries = list(_SENTENCE_START_RE.finditer(prefix))
        clause = prefix[boundaries[-1].end():] if boundaries else prefix
        clause = clause[-80:]
        if _NEGATED_BEFORE_RE.search(clause):
            continue
        suffix = lower_text[match.end():match.end() + 40]
        suffix = _SENTENCE_START_RE.split(suffix)[0]
        if _NEGATED_AFTER_RE.match(suffix):
            continue
        return True
    return False


# ── Non-QA gate ───────────────────────────────────────────────────────────
# Mirrors review_core's not_a_qa_document: a recipe or meeting note must not
# receive "Level 1 + 24 findings". Deliberately permissive - an immature but
# genuinely QA-related description ("we test manually, no documentation")
# must still be assessed.
_NOT_QA_PREFIX = r"(?<!poke )(?<!taste )(?<!float )(?<!toothpick )(?<!dough )"
_QA_SPECIFIC_RE = re.compile(
    r"\bqa\b|\bquality assurance\b|\bqc\b|\bdefects?\b|\bbugs?\b|\btesters?\b|"
    r"\btest[- ](?:plans?|cases?|strateg(?:y|ies)|suites?|automation|coverage|"
    r"environments?|execution|design|data|results?)\b|"
    r"\b(?:unit|integration|regression|smoke|sanity|acceptance|system|e2e|"
    r"end-to-end|exploratory|performance|security|manual|automated) tests?\b|"
    r"\btesting (?:strategy|process|effort|team|phase)\b|"
    r"\bregression\b|\btmmi\b|\bistqb\b|\buat\b|\bflaky\b|\bci/cd\b|"
    r"\bselenium\b|\bpytest\b|\bjunit\b|\bcode reviews?\b|\bpeer reviews?\b|"
    r"\b(?:verification|validation)\b",
    re.IGNORECASE,
)
_QA_PLAIN_TEST_RE = re.compile(_NOT_QA_PREFIX + r"\btest(?:s|ed|ing)?\b", re.IGNORECASE)
_QA_WEAK_RE = {
    k: re.compile(v, re.IGNORECASE) for k, v in {
        "release": r"\breleases?\b|\bdeploy(?:s|ed|ing|ment|ments)?\b",
        "software": r"\bsoftware\b|\bcode\b|\bcodebase\b|\bapps?\b|\bapplications?\b|\bbackend\b|\bfrontend\b",
        "dev": r"\bdevelopers?\b|\bengineers?\b|\bsprints?\b|\bagile\b|\bscrum\b",
        "requirements": r"\brequirements?\b|\buser stor(?:y|ies)\b|\btickets?\b|\bjira\b",
        "quality": r"\bquality\b|\bacceptance\b|\bcoverage\b",
        "pipeline": r"\bpipelines?\b|\bstaging\b|\bproduction\b|\bci\b|\bcd\b",
        "manual": r"\bmanual(?:ly)?\b|\bautomat(?:ed|ion|ically)\b|\bby hand\b",
        "compliance": r"\brisk management\b|\bgovernance\b|\bcompliance\b|\baudits?\b|\boversight\b|\blogging\b|\btechnical documentation\b|\btraining data\b",
        "check": r"\bchecks?\b|\bchecking\b|\bverif(?:y|ies|ied)\b|\bclick(?:s|ing)? around\b|\bsee if it works\b",
        "docs": r"\bdocumentation\b|\bprocess(?:es)?\b|\bchecklists?\b",
    }.items()
}


def _looks_like_qa_description(text: str) -> bool:
    if _QA_SPECIFIC_RE.search(text):
        return True
    hit = {k for k, rx in _QA_WEAK_RE.items() if rx.search(text)}
    if _QA_PLAIN_TEST_RE.search(text):
        return len(hit) >= 1
    if "software" in hit and len(hit) >= 2:
        return True
    if _is_ai_act_relevant(text.lower()):
        return True  # a (non-negated) AI/ML system description is in scope for the AI Act dimension
    return len(hit) >= 3


# Negation for the AI Act checks. A plain substring test scored "there is no
# human oversight" and "robustness has never been evaluated" as evidence, so a
# description listing only gaps passed Articles 9-15. The look-back stops at the
# sentence start or a ", but"/", and we" turn ("no test plan yet, but we keep an
# audit log"); a plain comma does not stop it, so "no human oversight, logging or
# robustness testing" stays negated. The look-ahead only takes a negated verb
# attached to the keyword ("training data is not versioned", "training data
# quality has not been checked"), not a later clause ("logging is on and we do
# not drop events").
_AI_ACT_NEGATORS = _NEGATORS + (" lack ", " lacks ", "lacking ", "cannot ", "absence of")
# "no model is deployed without human oversight" affirms the practice.
_DOUBLE_NEGATIVE_RE = re.compile(r"\b(?:no|never|nothing|nobody)\b.*\bwithout\s+(?:\w+\s+)?$")
_AI_ACT_CLAUSE_START_RE = re.compile(r"[.!?;\n]|,\s*(?:and\s+|while\s+)?(?:but|we|while)\b|\bbut\b")
_NEGATED_AFTER_KEYWORD_RE = re.compile(
    r"(?:\s+[\w-]+)?\s+(?:(?:is|are|was|were|has|have|had)\s+(?:been\s+)?(?:not|never)\b"
    r"|(?:isn't|aren't|wasn't|weren't|hasn't|haven't|hadn't)\b)"
)


def _ai_act_evidence(lower_text: str, keyword: str) -> bool:
    """True if `keyword` occurs at least once without a negation in its clause."""
    for match in re.finditer(re.escape(keyword), lower_text):
        before = lower_text[max(0, match.start() - _NEGATION_WINDOW_CHARS):match.start()]
        before = _AI_ACT_CLAUSE_START_RE.split(before)[-1]
        if any(neg in " " + before for neg in _AI_ACT_NEGATORS) and not _DOUBLE_NEGATIVE_RE.search(before):
            continue
        if _NEGATED_AFTER_KEYWORD_RE.match(lower_text, match.end()):
            continue
        return True
    return False


def _score_ai_act(lower_text: str) -> tuple:
    """Returns (dimension_scores: dict, findings: list[MaturityFinding]).
    Only called when _is_ai_act_relevant() is True."""
    scores = {}
    findings = []
    for dimension_key, severity, keywords, citation_query in _AI_ACT_CHECKS:
        present = any(_ai_act_evidence(lower_text, k) for k in keywords)
        scores[dimension_key] = 100 if present else 0
        if not present:
            article_ref = citation_query.split("EU AI Act ")[1]  # e.g. "Article 9 risk management system"
            findings.append(MaturityFinding(
                framework="eu_ai_act",
                dimension=dimension_key,
                level=None,
                severity=severity,
                message=f"No evidence found for {dimension_key.replace('_', ' ')} ({article_ref}).",
                evidence=dimension_key,
                citation_queries=[citation_query],
            ))
    return scores, findings


# Sentence ends, blank lines, and bullet starts (a bare newline is NOT a
# boundary: hard-wrapped prose must stay one segment).
_SEGMENT_SPLIT_RE = re.compile(r"[.!?;]+|\n\s*\n|\n\s*[-*•]\s")


def _keyword_list_filter(cleaned: str) -> tuple:
    """(evidence_text, looks_like_keyword_list). When most of the input is
    not prose (a bare comma/newline-separated list of QA terms), only the
    sentence-like segments are kept as evidence - listing keywords is not
    evidence of practice."""
    segments = [seg.strip() for seg in _SEGMENT_SPLIT_RE.split(cleaned) if seg.strip()]
    prose = [seg for seg in segments if is_sentence_like(seg)]
    total = sum(len(seg) for seg in segments)
    prose_chars = sum(len(seg) for seg in prose)
    if total and len(cleaned.split()) >= 8 and prose_chars / total < 0.4:
        return "\n".join(prose), True
    return cleaned, False


def assess_maturity(text: str) -> MaturityResult:
    """Deterministically assess QA process maturity from a free-text
    description or pasted document. No LLM anywhere in this call path."""
    raw_len = len(text or "")
    cleaned = _strip_front_matter_and_footer(text or "")
    if len(cleaned) > MAX_INPUT_CHARS:
        cleaned = cleaned[:MAX_INPUT_CHARS]

    if len(cleaned) < MIN_CONTENT_CHARS:
        return MaturityResult(
            status="insufficient_content",
            indicative_tmmi_level=0,
            tmmi_dimension_scores={},
            ai_act_relevant=False,
            ai_act_dimension_scores={},
            ai_act_note="",
            findings=[],
            disclaimer=_DISCLAIMER,
            stats={"char_count": len(cleaned), "raw_char_count": raw_len,
                   "reason": f"content is under {MIN_CONTENT_CHARS} characters after cleanup"},
        )

    lang = detect_language(cleaned)
    if lang["reliable"] and not _looks_like_qa_description(cleaned):
        return MaturityResult(
            status=STATUS_NOT_QA,
            indicative_tmmi_level=0,
            disclaimer=_DISCLAIMER,
            stats={"char_count": len(cleaned), "raw_char_count": raw_len,
                   "reason": "the input has no software-testing/QA vocabulary; "
                             "no level or findings were produced"},
            language=lang["language"],
            language_warning=lang["warning"],
        )
    if lang["reliable"]:
        evidence_text, keyword_list = _keyword_list_filter(cleaned)
    else:
        # The prose heuristic is English-based; don't misflag foreign text.
        evidence_text, keyword_list = cleaned, False

    lower_text = evidence_text.lower()

    tmmi_scores, tmmi_findings = _score_tmmi(evidence_text, lower_text)
    indicative_level = _indicative_level(tmmi_scores)

    ai_act_relevant = _is_ai_act_relevant(cleaned.lower())
    ai_act_scores, ai_act_findings = ({}, [])
    ai_act_note = ""
    if ai_act_relevant:
        ai_act_scores, ai_act_findings = _score_ai_act(lower_text)
        ai_act_note = _AI_ACT_NOTE

    word_count = len(cleaned.split())
    return MaturityResult(
        status="ok",
        indicative_tmmi_level=indicative_level,
        tmmi_dimension_scores=tmmi_scores,
        ai_act_relevant=ai_act_relevant,
        ai_act_dimension_scores=ai_act_scores,
        ai_act_note=ai_act_note,
        findings=tmmi_findings + ai_act_findings,
        disclaimer=_DISCLAIMER,
        stats={"char_count": len(cleaned), "word_count": word_count, "ai_act_relevant": ai_act_relevant},
        language=lang["language"],
        language_warning=lang["warning"],
        score_reliable=lang["reliable"],
        keyword_list_warning=KEYWORD_LIST_WARNING if keyword_list else "",
        detection_caveat=DETECTION_CAVEAT,
    )
