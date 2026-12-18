"""Pytest wrapper executing the Golden Evaluation Regression Harness in CI."""

from __future__ import annotations

import json

from eval.run_evaluation import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_EVALSET_PATH,
    run_static_golden_evaluation,
)


def test_golden_evalset_and_config_are_valid_json():
    evalset = json.loads(DEFAULT_EVALSET_PATH.read_text(encoding="utf-8"))
    config = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))

    assert evalset["eval_set_id"] == "family_travel_concierge_golden_v1"
    assert len(evalset["eval_cases"]) >= 6
    assert "criteria" in config
    assert config["criteria"]["tool_trajectory_avg_score"] >= 0.8


def test_static_golden_regression_suite_passes_100_percent():
    report = run_static_golden_evaluation(DEFAULT_EVALSET_PATH)
    assert report.total_cases >= 6
    failed = [r for r in report.results if not r.passed]
    assert failed == [], f"Golden regression failures: {failed}"
    assert report.pass_rate == 1.0
