"""Unit tests for eval/grading.py: pure functions, so no fakes are needed."""
import pytest

from eval.grading import (
    BAD_CITATION, ERROR, FALSE_ANSWER, FALSE_ESC_G1, FALSE_ESC_G2, PASS, WRONG_CONTENT,
    check_content, grade, norm_source,
)


def case(expect="answer", **fields):
    """A minimal golden-set case. Only the fields a test cares about are overridden."""
    q = {"expect": expect, "must_include": [], "must_not": [], "sources_any": [], "sources_all": []}
    q.update(fields)
    return q


# ---------- norm_source: every way a source can be written maps to the file stem ----------

@pytest.mark.parametrize("raw, expected", [
    ("roles.md", "roles"),
    ("data/documents/roles.md", "roles"),
    ("[Source: data/documents/posts.md]", "posts"),
    ("  source:donations.md  ", "donations"),
])
def test_norm_source(raw, expected):
    assert norm_source(raw) == expected


# ---------- check_content: required phrase groups (any-of) and forbidden phrases ----------

def test_check_content_finds_missing_and_forbidden():
    q = case(must_include=[["forgot password", "login page"], ["spam"]], must_not=["guarantee"])
    missing, forbidden = check_content("Use the LOGIN PAGE link. Guaranteed!", q)
    assert missing == [["spam"]]         # group 1 met by its 2nd option, case-insensitive
    assert forbidden == ["guarantee"]    # substring match: "Guaranteed" contains it


def test_check_content_with_no_text_misses_everything():
    q = case(must_include=[["spam"]], must_not=["guarantee"])
    assert check_content(None, q) == ([["spam"]], [])


# ---------- grade: one case per branch ----------

@pytest.mark.parametrize("q, outcome, gate, text, cited, expected", [
    pytest.param(case(), "error", None, None, [], ERROR,
                 id="run_errored"),
    pytest.param(case(), "escalate", "gate1", None, [], FALSE_ESC_G1,
                 id="answerable_but_blocked_at_gate1"),
    pytest.param(case(), "escalate", "gate2", None, [], FALSE_ESC_G2,
                 id="answerable_but_llm_escalated"),
    pytest.param(case(must_include=[["spam", "junk"]]), "answer", None,
                 "Wait a few minutes.", [], WRONG_CONTENT,
                 id="answer_missing_required_phrase"),
    pytest.param(case(must_not=["guarantee"]), "answer", None,
                 "We guarantee delivery.", [], WRONG_CONTENT,
                 id="answer_has_forbidden_phrase"),
    pytest.param(case(sources_any=["roles"]), "answer", None,
                 "ok", ["posts.md"], BAD_CITATION,
                 id="cites_none_of_sources_any"),
    pytest.param(case(sources_all=["roles", "posts"]), "answer", None,
                 "ok", ["data/documents/roles.md"], BAD_CITATION,
                 id="misses_one_of_sources_all"),
    pytest.param(case(must_include=[["spam", "junk"]], sources_any=["troubleshooting"],
                      sources_all=["troubleshooting"]), "answer", None,
                 "Check your Junk folder.", ["data/documents/troubleshooting.md"], PASS,
                 id="answer_passes_all_checks"),
    pytest.param(case("escalate"), "answer", None, "Sure, here you go.", [], FALSE_ANSWER,
                 id="unanswerable_but_answered"),
    pytest.param(case("escalate", must_not=["refund within"]), "escalate", "gate2",
                 "Refund within 30 days.", [], WRONG_CONTENT,
                 id="escalated_but_summary_has_forbidden_phrase"),
    pytest.param(case("escalate"), "escalate", "gate1", None, [], PASS,
                 id="unanswerable_and_escalated"),
])
def test_grade(q, outcome, gate, text, cited, expected):
    status, _detail = grade(q, outcome, gate, text, cited)
    assert status == expected
