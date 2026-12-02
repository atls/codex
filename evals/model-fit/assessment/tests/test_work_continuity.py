import json
import unittest
from unittest.mock import Mock, patch

from vector_prime.application.assessment.exceptions.unknown_speed_change import (
    UnknownSpeedChange,
)
from vector_prime.application.assessment.helpers.context import restore_context
from vector_prime.application.assessment.helpers.decision import empty_decision
from vector_prime.application.assessment.lifecycle import assess
from vector_prime.application.assessment.types.context import (
    ContextAugmentation,
    NativeProfileObservation,
)


class AvailableProfiles:
    def supported(self, profile):
        return profile["model"] in {
            "fixture-luna",
            "fixture-sol",
            "fixture-astra",
        } and (profile["speed"] != "fast" or profile["model"] != "fixture-sol")


class WorkContinuityTests(unittest.TestCase):
    luna = {"model": "fixture-luna", "effort": "low", "speed": None}
    sol = {"model": "fixture-sol", "effort": "medium", "speed": None}
    astra = {"model": "fixture-astra", "effort": "high", "speed": None}
    target = {
        "model": sol["model"],
        "effort": sol["effort"],
        "official_source_url": "https://developers.openai.com/api/docs/guides/model-selection",
        "official_guidance": "Choose a profile for the required work.",
        "task_inference": "Measure growth and verify the calculation.",
        "model_reason": "The model supports the required measurement and analysis.",
        "effort_reason": "The estimate requires checking data and assumptions.",
    }
    source_text = "Fixture official sources and catalog."
    native = [{"type": "text", "text": "Finish the analysis.", "text_elements": []}]

    def allocation(self, relation="execution", target=None, state_dependency=None):
        return {
            "work_relation": relation,
            "state_dependency": state_dependency,
            "target": target,
        }

    def run_assessment(self, evaluator, active=None, diagnostics=None, **request):
        return assess(
            {
                "task": "Finish the analysis.",
                "context": "The initial report is available. The analysis is still due.",
                "input": self.native,
                "active_profile": active or self.luna,
                **request,
            },
            "fixture-sol",
            "low",
            45,
            diagnostics=diagnostics,
            source_reader=lambda: (self.source_text, AvailableProfiles()),
            evaluator=evaluator,
        )

    def test_blind_packet_is_identical_for_three_active_profiles(self):
        packets = []
        for active, label in [
            (self.luna, "recommend_stronger"),
            (self.sol, "keep"),
            (self.astra, "recommend_lighter"),
        ]:
            with self.subTest(active=active):
                evaluator = Mock(
                    side_effect=[
                        self.allocation(target=self.target),
                        {
                            "decision": label,
                            "reason": "Comparison of the fixed profiles.",
                        },
                    ]
                )
                result = self.run_assessment(evaluator, active)
                first = evaluator.call_args_list[0]
                packets.append(
                    json.dumps(
                        {
                            "instructions": first.args[0],
                            "prompt": first.args[1],
                            "schema": first.kwargs["output_schema"],
                            "native_input": first.kwargs["native_input"],
                        },
                        sort_keys=True,
                    )
                )
                self.assertIs(first.kwargs["native_input"], self.native)
                self.assertEqual(result["decision"], label)
                self.assertEqual(result["active_model"], active["model"])
                self.assertEqual(result["active_effort"], active["effort"])
                self.assertIsNone(result["active_speed"])
                if label == "keep":
                    evaluator.assert_called_once()
                    self.assertIsNone(result["recommended_model"])
                    self.assertIsNone(result["recommended_effort"])
                else:
                    self.assertEqual(evaluator.call_count, 2)
                    comparison = evaluator.call_args_list[1]
                    self.assertIsNone(comparison.kwargs["native_input"])
                    self.assertIn(active["model"], comparison.args[1])
                    self.assertIn(self.target["model"], comparison.args[1])
                    self.assertEqual(
                        set(comparison.kwargs["output_schema"]["properties"]),
                        {"decision", "reason"},
                    )
                    self.assertEqual(result["recommended_model"], self.target["model"])
                    self.assertEqual(
                        result["recommended_effort"], self.target["effort"]
                    )
                    self.assertIsNone(result["recommended_speed"])
                    self.assertIn(self.target["model_reason"], result["reason"])
                    self.assertIn(self.target["effort_reason"], result["reason"])

        self.assertEqual(len(set(packets)), 1)
        for field in (
            "active_model",
            "active_effort",
            "active_speed",
            "active_profile",
        ):
            self.assertNotIn(field, packets[0])
        for profile in (self.luna, self.sol, self.astra):
            self.assertNotIn(profile["model"], packets[0])

    def test_discussion_and_uncertainty_use_the_runtime_guard(self):
        for relation, target, decision, origin in [
            ("discussion", self.target, "keep", "discussion_rule"),
            ("uncertain", self.target, "unknown", "uncertain_relation"),
            ("execution", None, "unknown", "evaluator"),
        ]:
            with self.subTest(relation=relation):
                evaluator = Mock(return_value=self.allocation(relation, target=target))
                diagnostics = {}
                result = self.run_assessment(evaluator, diagnostics=diagnostics)
                evaluator.assert_called_once()
                self.assertEqual(result["decision"], decision)
                self.assertEqual(result["active_model"], self.luna["model"])
                self.assertEqual(result["active_effort"], self.luna["effort"])
                self.assertIsNone(result["recommended_model"])
                self.assertIsNone(result["recommended_effort"])
                self.assertNotIn("work_relation", result)
                self.assertEqual(diagnostics["decision_origin"], origin)
                self.assertEqual(diagnostics["work_relation"], relation)

    def test_invalid_allocation_stops_before_awarding_a_profile(self):
        for output in [
            {"target": self.target, "state_dependency": None},
            self.allocation(target=self.target, state_dependency="retained_choice"),
            self.allocation(target={**self.target, "model": "unavailable"}),
            self.allocation(target={**self.target, "speed": "fast"}),
            self.allocation(target={**self.target, "effort_reason": ""}),
            self.allocation(target={**self.target, "model_reason": ""}),
            self.allocation(
                target={**self.target, "official_source_url": "https://example.com"}
            ),
            {**self.allocation(target=self.target), "active_model": self.luna["model"]},
        ]:
            with self.subTest(output=output):
                evaluator = Mock(return_value=output)
                with self.assertRaises(ValueError):
                    self.run_assessment(evaluator)
                evaluator.assert_called_once()

    def test_comparison_cannot_replace_the_allocated_profile(self):
        comparison = {
            "decision": "recommend_stronger",
            "reason": "The required analysis benefits from a stronger profile.",
            "recommended_model": self.astra["model"],
        }
        evaluator = Mock(side_effect=[self.allocation(target=self.target), comparison])
        with self.assertRaisesRegex(ValueError, "direction schema"):
            self.run_assessment(evaluator)
        self.assertEqual(evaluator.call_count, 2)

    def test_ambiguous_direction_returns_unknown_with_current_profile(self):
        evaluator = Mock(
            side_effect=[
                self.allocation(target=self.target),
                {
                    "decision": "unknown",
                    "reason": "The tradeoff has no supported direction.",
                },
            ]
        )
        result = self.run_assessment(evaluator)
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(result["active_model"], self.luna["model"])
        self.assertIsNone(result["recommended_model"])

    def test_direction_still_validates_same_model_effort(self):
        evaluator = Mock(
            side_effect=[
                self.allocation(target={**self.target, "model": self.luna["model"]}),
                {
                    "decision": "recommend_lighter",
                    "reason": "Incorrect relative direction.",
                },
            ]
        )
        with self.assertRaisesRegex(ValueError, "reasoning effort direction"):
            self.run_assessment(evaluator)

    def test_blind_allocation_cannot_change_known_speed_to_fit_a_model(self):
        active = {**self.luna, "speed": "fast"}
        evaluator = Mock(return_value=self.allocation(target=self.target))
        result = self.run_assessment(evaluator, active)
        evaluator.assert_called_once()
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(result["active_speed"], "fast")
        self.assertIsNone(result["recommended_speed"])

    def test_explicit_reselection_uses_existing_state_aware_evaluation(self):
        old = {
            **empty_decision(
                self.luna, "recommend_stronger", "The user requested reassessment."
            ),
            "work_relation": "explicit_reselection",
            "recommended_effort": "medium",
            "official_source_url": self.target["official_source_url"],
            "official_guidance": self.target["official_guidance"],
            "task_inference": self.target["task_inference"],
        }
        evaluator = Mock(side_effect=[self.allocation("explicit_reselection"), old])
        diagnostics = {}
        result = self.run_assessment(
            evaluator, diagnostics=diagnostics, task="Reconsider my reasoning effort."
        )
        self.assertEqual(result["decision"], "recommend_stronger")
        self.assertEqual(result["recommended_effort"], "medium")
        self.assertEqual(diagnostics["work_relation"], "explicit_reselection")
        self.assertNotIn(self.luna["model"], evaluator.call_args_list[0].args[0])
        stateful = evaluator.call_args_list[1]
        self.assertIn(self.luna["model"], stateful.args[0])
        self.assertIs(stateful.kwargs["native_input"], self.native)
        self.assertEqual(
            stateful.kwargs["output_schema"]["properties"]["active_speed"],
            {"type": "null"},
        )

    def test_speed_reselection_keeps_the_legacy_known_and_unknown_boundary(self):
        for speed in ("standard", None):
            with self.subTest(speed=speed):
                active = {**self.luna, "speed": speed}
                old = {
                    **empty_decision(
                        active, "recommend_faster", "The user wants less latency."
                    ),
                    "work_relation": "execution",
                    "recommended_speed": "fast",
                    "official_source_url": self.target["official_source_url"],
                    "official_guidance": self.target["official_guidance"],
                    "task_inference": self.target["task_inference"],
                }
                evaluator = Mock(
                    side_effect=[self.allocation(state_dependency="speed"), old]
                )
                if speed is None:
                    with self.assertRaises(UnknownSpeedChange):
                        self.run_assessment(
                            evaluator, active, task="Use Fast if appropriate."
                        )
                else:
                    result = self.run_assessment(
                        evaluator, active, task="Use Fast if appropriate."
                    )
                    self.assertEqual(result["decision"], "recommend_faster")
                    self.assertEqual(result["active_speed"], speed)
                    self.assertEqual(result["recommended_speed"], "fast")
                self.assertEqual(evaluator.call_count, 2)
                blind, stateful = evaluator.call_args_list
                self.assertIn(
                    "active_speed", stateful.kwargs["output_schema"]["properties"]
                )
                self.assertNotIn(
                    "active_speed", blind.kwargs["output_schema"]["properties"]
                )

    def test_host_choice_remains_available_without_revealing_the_seed(self):
        for active in (self.luna, self.sol, self.astra):
            with self.subTest(active=active):
                context = restore_context(
                    {"active_profile": active, "context": "Same work."},
                    ContextAugmentation(NativeProfileObservation(active, True), None),
                )["context"]
                self.assertIn(
                    "The native chat owner selected the current profile", context
                )
                self.assertNotIn(active["model"], context)
                self.assertNotIn(active["effort"], context)
                evaluator = Mock(
                    side_effect=[
                        self.allocation(state_dependency="retained_choice"),
                        {
                            **empty_decision(
                                active, "keep", "The user chose this profile."
                            ),
                            "work_relation": "execution",
                        },
                    ]
                )
                result = self.run_assessment(evaluator, active, context=context)
                self.assertEqual(result["decision"], "keep")
                self.assertNotIn(active["model"], evaluator.call_args_list[0].args[1])
                self.assertIn(active["model"], evaluator.call_args_list[1].args[0])

    def test_verified_prior_choice_skips_model_and_sources(self):
        diagnostics = {}
        result = assess(
            {
                "task": "Continue the agreed work.",
                "active_profile": self.luna,
                "prior_choice": {
                    "user_selected": True,
                    "same_work": True,
                    "profile": self.luna,
                },
            },
            "fixture-sol",
            "low",
            45,
            diagnostics=diagnostics,
            source_reader=lambda: self.fail("Unexpected source lookup"),
            evaluator=lambda *args, **kwargs: self.fail("Unexpected inference"),
        )
        self.assertEqual(result["decision"], "keep")
        self.assertEqual(diagnostics["decision_origin"], "user_choice")
        self.assertNotIn("work_relation", diagnostics)

    def test_stages_share_one_deadline_and_preserve_distinct_native_receipts(self):
        for elapsed in (30, 45):
            with self.subTest(first_stage_seconds=elapsed):
                clock = 0
                budgets = []

                def evaluate(
                    instructions, prompt, model, effort, timeout, diagnostics, **kwargs
                ):
                    nonlocal clock
                    budgets.append(timeout)
                    if len(budgets) == 1:
                        clock = elapsed
                        diagnostics.update(
                            native_thread_id="first",
                            native_turn_id="allocate",
                            native_status="completed",
                            usage={"total": {"totalTokens": 100}},
                        )
                        return self.allocation(target=self.target)
                    diagnostics.update(
                        native_thread_id="second",
                        native_turn_id="compare",
                        native_status="completed",
                        usage={"total": {"totalTokens": 50}},
                    )
                    return {
                        "decision": "recommend_stronger",
                        "reason": "Comparison evidence.",
                    }

                diagnostics = {}
                with patch(
                    "vector_prime.application.assessment.lifecycle.monotonic",
                    lambda: clock,
                ):
                    if elapsed == 45:
                        with self.assertRaises(TimeoutError):
                            self.run_assessment(evaluate, diagnostics=diagnostics)
                        self.assertEqual(budgets, [45])
                        self.assertNotIn("native_turn_id", diagnostics["stages"][1])
                    else:
                        result = self.run_assessment(evaluate, diagnostics=diagnostics)
                        self.assertEqual(result["decision"], "recommend_stronger")
                        self.assertEqual(budgets, [45, 15])
                        self.assertEqual(
                            diagnostics["stages"][1]["native_turn_id"], "compare"
                        )
                        self.assertEqual(
                            diagnostics["stages"][1]["native_thread_id"], "second"
                        )
                        self.assertEqual(
                            diagnostics["usage"]["total"]["totalTokens"], 150
                        )
                    self.assertEqual(
                        diagnostics["stages"][0]["native_turn_id"], "allocate"
                    )
                    self.assertEqual(
                        diagnostics["stages"][0]["native_thread_id"], "first"
                    )
                    self.assertEqual(
                        diagnostics["stages"][0]["elapsed_ms"], elapsed * 1000
                    )
                    self.assertNotEqual(
                        diagnostics["stages"][0]["prompt_sha256"],
                        diagnostics["stages"][1]["prompt_sha256"],
                    )
