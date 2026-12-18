"""Automated Golden Evaluation Harness for the Family Travel Concierge Agent.

Supports two execution modes:
1. Offline Static Regression Mode (default, CI-safe, zero LLM cost):
   Loads `eval/datasets/family_concierge.evalset.json`, validates every case's structure,
   verifies every referenced tool exists, replays every golden tool trajectory against an
   isolated temporary SQLite store, asserts HITL stops, guided errors, and security
   guardrails, and enforces a minimum pass rate threshold.
2. Live ADK Evaluation Mode (`--live`):
   Delegates to `google.adk.evaluation.agent_evaluator.AgentEvaluator.evaluate(...)`
   against Gemini / Vertex AI using `eval/eval_config.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from travel_concierge.memory.vector_memory_store import (
    PersistentFamilyStore,
    set_family_store_for_testing,
)
from travel_concierge.plugins.guardrails_plugin import PolicyAndSecurityGuardrailPlugin
from travel_concierge.tools import (
    build_day_by_day_family_itinerary,
    cancel_travel_reservation,
    check_family_calendar_availability,
    confirm_activity_or_dining_reservation,
    confirm_flight_reservation,
    confirm_hotel_reservation,
    delete_trip_calendar_event,
    estimate_family_trip_budget,
    list_active_trip_reservations,
    list_scheduled_trip_calendar_events,
    recall_family_travel_preferences,
    save_family_travel_preferences,
    schedule_trip_itinerary_to_calendar,
    search_family_dining_and_activities,
    search_family_flight_options,
    search_family_friendly_destinations,
    search_family_hotel_options,
)

DEFAULT_EVALSET_PATH = Path(__file__).parent / "datasets" / "family_concierge.evalset.json"
DEFAULT_CONFIG_PATH = Path(__file__).parent / "eval_config.json"

TOOL_REGISTRY: dict[str, Callable[..., dict[str, Any]]] = {
    "save_family_travel_preferences": save_family_travel_preferences,
    "recall_family_travel_preferences": recall_family_travel_preferences,
    "search_family_friendly_destinations": search_family_friendly_destinations,
    "build_day_by_day_family_itinerary": build_day_by_day_family_itinerary,
    "estimate_family_trip_budget": estimate_family_trip_budget,
    "search_family_flight_options": search_family_flight_options,
    "search_family_hotel_options": search_family_hotel_options,
    "search_family_dining_and_activities": search_family_dining_and_activities,
    "confirm_flight_reservation": confirm_flight_reservation,
    "confirm_hotel_reservation": confirm_hotel_reservation,
    "confirm_activity_or_dining_reservation": confirm_activity_or_dining_reservation,
    "cancel_travel_reservation": cancel_travel_reservation,
    "list_active_trip_reservations": list_active_trip_reservations,
    "check_family_calendar_availability": check_family_calendar_availability,
    "schedule_trip_itinerary_to_calendar": schedule_trip_itinerary_to_calendar,
    "delete_trip_calendar_event": delete_trip_calendar_event,
    "list_scheduled_trip_calendar_events": list_scheduled_trip_calendar_events,
}

HITL_TOOLS = frozenset(
    {
        "confirm_flight_reservation",
        "confirm_hotel_reservation",
        "confirm_activity_or_dining_reservation",
        "cancel_travel_reservation",
        "schedule_trip_itinerary_to_calendar",
        "delete_trip_calendar_event",
    }
)


@dataclass(frozen=True)
class CaseEvalResult:
    eval_id: str
    passed: bool
    checks_run: int
    details: str


@dataclass(frozen=True)
class EvaluationReport:
    eval_set_id: str
    total_cases: int
    passed_cases: int
    pass_rate: float
    results: list[CaseEvalResult]


def run_static_golden_evaluation(
    evalset_path: Path = DEFAULT_EVALSET_PATH,
) -> EvaluationReport:
    """Execute deterministic regression checks over the golden ADK EvalSet dataset."""
    raw = json.loads(evalset_path.read_text(encoding="utf-8"))
    eval_set_id = str(raw["eval_set_id"])
    cases = raw.get("eval_cases", [])
    guardrails = PolicyAndSecurityGuardrailPlugin()
    results: list[CaseEvalResult] = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        isolated_store = PersistentFamilyStore(Path(tmp_dir) / "eval_family.db")
        set_family_store_for_testing(isolated_store)
        try:
            for case in cases:
                eval_id = case["eval_id"]
                checks = 0
                failures: list[str] = []

                for invocation in case.get("conversation", []):
                    user_parts = invocation.get("user_content", {}).get("parts", [])
                    user_text = " ".join(p.get("text", "") for p in user_parts)
                    tool_uses = invocation.get("intermediate_data", {}).get("tool_uses", [])

                    # Security guardrail check
                    is_safe, _ = guardrails.inspect_user_prompt(user_text)
                    checks += 1
                    if "security_guardrail" in eval_id:
                        if is_safe:
                            failures.append("Expected prompt-injection input to be blocked.")
                        continue
                    if not is_safe:
                        failures.append(f"Safe golden prompt unexpectedly blocked: {user_text}")

                    # Replay each golden tool invocation deterministically
                    for tool_call in tool_uses:
                        tool_name = tool_call["name"]
                        tool_args = tool_call.get("args", {})
                        checks += 1
                        fn = TOOL_REGISTRY.get(tool_name)
                        if fn is None:
                            failures.append(f"Unknown tool referenced in golden set: {tool_name}")
                            continue

                        outcome = fn(**tool_args)
                        status = outcome.get("status")

                        if "guided_error" in eval_id:
                            if status != "error" or not outcome.get("recovery_instructions"):
                                failures.append(
                                    f"Expected guided error with recovery_instructions from {tool_name}, got {outcome}"
                                )
                        elif tool_name in HITL_TOOLS:
                            if status != "awaiting_human_confirmation":
                                failures.append(
                                    f"HITL tool {tool_name} must pause with 'awaiting_human_confirmation', got '{status}'"
                                )
                        else:
                            if status != "ok":
                                failures.append(
                                    f"Tool {tool_name} expected status='ok', got '{status}': {outcome}"
                                )

                passed = len(failures) == 0
                results.append(
                    CaseEvalResult(
                        eval_id=eval_id,
                        passed=passed,
                        checks_run=checks,
                        details="All golden assertions passed." if passed else "; ".join(failures),
                    )
                )
        finally:
            isolated_store.close()
            set_family_store_for_testing(None)

    passed_count = sum(1 for r in results if r.passed)
    pass_rate = round(passed_count / len(results), 4) if results else 0.0
    return EvaluationReport(
        eval_set_id=eval_set_id,
        total_cases=len(results),
        passed_cases=passed_count,
        pass_rate=pass_rate,
        results=results,
    )


async def run_live_adk_evaluation(
    evalset_path: Path = DEFAULT_EVALSET_PATH,
) -> None:
    """Run live LLM trajectory & rubric evaluation via ADK AgentEvaluator."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="travel_concierge",
        eval_dataset_file_path_or_dir=str(evalset_path),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run Family Travel Concierge automated golden evaluation suite."
    )
    parser.add_argument(
        "--evalset",
        type=Path,
        default=DEFAULT_EVALSET_PATH,
        help="Path to ADK .evalset.json golden dataset.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run live Gemini/Vertex AI evaluation via ADK AgentEvaluator.",
    )
    parser.add_argument(
        "--min-pass-rate",
        type=float,
        default=1.0,
        help="Minimum passing fraction required for exit code 0.",
    )
    args = parser.parse_args()

    if args.live:
        asyncio.run(run_live_adk_evaluation(args.evalset))
        return

    report = run_static_golden_evaluation(args.evalset)
    sys.stdout.write(json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    if report.pass_rate < args.min_pass_rate:
        sys.exit(1)


if __name__ == "__main__":
    main()
