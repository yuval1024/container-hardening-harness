"""Recorded results under evals/results/ carry the outcome only (no messages, models, costs,
timings, tool versions, host details or registry names)."""

from __future__ import annotations

import json

import common
import pytest

RESULTS = common.RESULTS_DIR
SCORES = sorted(RESULTS.glob("*/*/*/*/score.json"))
GRADES = sorted(RESULTS.glob("*/*/*/*/grade-*.json"))
SUMMARIES = sorted(RESULTS.glob("*/summary.json"))
SUMMARY_ENTRY_KEYS = {"result", "passed", "score", "hard_fail", "infra_error", "error_reason",
                      "docker_checks", "mandatory_skipped", "validation_hook", "failed_checks",
                      "error_checks", "warnings", "grades", "dir", "grader_agreement"}


def test_there_are_recorded_results():
    assert SCORES and SUMMARIES


def test_no_execution_records_are_published():
    assert not list(RESULTS.rglob("execution.json"))


@pytest.mark.parametrize("path", SCORES, ids=lambda p: str(p.relative_to(RESULTS)))
def test_score_record_keeps_the_outcome_only(path):
    record = json.loads(path.read_text())
    assert set(record) <= set(common.PUBLIC_SCORE_KEYS), set(record) - set(common.PUBLIC_SCORE_KEYS)
    for check in record["checks"]:
        assert set(check) <= set(common.PUBLIC_CHECK_KEYS), check
        if "evidence" in check:
            assert common.public_evidence(check["evidence"]) == check["evidence"], check


@pytest.mark.parametrize("path", GRADES, ids=lambda p: str(p.relative_to(RESULTS)))
def test_grade_record_keeps_the_outcome_only(path):
    record = json.loads(path.read_text())
    assert set(record) <= set(common.PUBLIC_GRADE_KEYS), record


@pytest.mark.parametrize("path", SUMMARIES, ids=lambda p: str(p.relative_to(RESULTS)))
def test_summary_keeps_the_outcome_only(path):
    summary = json.loads(path.read_text())
    assert set(summary) == {"label", "n_per_cell", "skills"}, set(summary)
    for cases in summary["skills"].values():
        for per_executor in cases.values():
            for entry in per_executor.values():
                assert set(entry) <= SUMMARY_ENTRY_KEYS, set(entry) - SUMMARY_ENTRY_KEYS


def test_removed_keys_are_not_in_the_public_shapes():
    removed = set(common.REMOVED_RECORD_KEYS)
    assert not removed & set(common.PUBLIC_SCORE_KEYS)
    assert not removed & set(common.PUBLIC_CHECK_KEYS)
    assert not removed & set(common.PUBLIC_GRADE_KEYS)
    assert not removed & SUMMARY_ENTRY_KEYS


def test_public_score_drops_telemetry_and_host_evidence():
    full = {
        "skill": "s", "case": "c", "executor": "claude", "result": "PASS", "passed": True,
        "score": 1.0, "hard_fail": False, "infra_error": False, "docker_checks": True,
        "mandatory_skipped": [], "environment": {"executor_model": ["m"],
                                                 "executor_cost_usd": 1.0},
        "tool_versions": {"trivy": "0.77.0"}, "timings": {"build": 3.0},
        "checks": [
            {"id": "a", "status": "pass", "weight": 1, "evidence": "final stage USER: 10001"},
            {"id": "b", "status": "pass",
             "evidence": "REGISTRY=localhost/safecontainers/eval-claude"},
            {"id": "c", "status": "fail", "evidence": "make build -> rc=0 in 33.8s"},
            {"id": "d", "status": "pass", "evidence": "624 GB free on /var/lib/docker"},
            {"id": "e", "status": "pass", "evidence": "x" * 300},
        ]}
    public = common.public_score(full)
    assert set(public) <= set(common.PUBLIC_SCORE_KEYS)
    assert public["checks"] == [
        {"id": "a", "status": "pass", "evidence": "final stage USER: 10001"},
        {"id": "b", "status": "pass"}, {"id": "c", "status": "fail"},
        {"id": "d", "status": "pass"}, {"id": "e", "status": "pass"}]


def test_public_grade_keeps_scores_not_judge_details():
    grade = {"status": "ok", "total": 7, "max": 8, "grader_cli": "x 1.0", "model": ["m"],
             "criteria": [{"id": "a", "score": 2, "reason": "long text"}]}
    assert common.public_grade(grade) == {"status": "ok", "total": 7, "max": 8,
                                          "criteria": [{"id": "a", "score": 2}]}
