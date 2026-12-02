import hashlib
import json

from vector_prime.application.assessment.types.request import ProfileAssessmentInput
from vector_prime.application.assessment.types.work_relation import WorkRelation
from vector_prime.application.submission.types.json import JsonValue


def record_user_choice(
    diagnostics: dict[str, JsonValue] | None, request: ProfileAssessmentInput
) -> None:
    if diagnostics is not None:
        diagnostics.update(
            {
                "prompt_sha256": hashlib.sha256(
                    json.dumps(request, sort_keys=True, ensure_ascii=False).encode()
                ).hexdigest(),
                "user_choice_bypass": True,
                "agent_messages": 0,
                "skill_item_seen": False,
                "tool_types": [],
                "events": [{"event": "confirmed_user_choice_bypass"}],
                "usage": None,
            }
        )


def record_work_relation(
    diagnostics: dict[str, JsonValue] | None, relation: WorkRelation
) -> None:
    if diagnostics is not None:
        diagnostics["work_relation"] = relation.value
        diagnostics["decision_origin"] = {
            WorkRelation.DISCUSSION: "discussion_rule",
            WorkRelation.UNCERTAIN: "uncertain_relation",
        }.get(relation, "evaluator")


def record_stage(
    diagnostics: dict[str, JsonValue],
    stage: str,
    prompt: str,
    observed: dict[str, JsonValue],
    elapsed_ms: int,
    outcome: str,
) -> None:
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
    diagnostics.setdefault("prompt_sha256", prompt_hash)
    receipts = diagnostics.get("stages")
    if not isinstance(receipts, list):
        receipts = []
    receipts.append(
        {
            "stage": stage,
            "prompt_sha256": prompt_hash,
            "elapsed_ms": elapsed_ms,
            "outcome": outcome,
            **{
                key: value
                for key in ("native_thread_id", "native_turn_id", "native_status")
                if isinstance((value := observed.get(key)), str)
            },
        }
    )
    diagnostics["stages"] = receipts
    for key in ("events", "tool_types"):
        previous, current = diagnostics.get(key), observed.get(key)
        if isinstance(current, list):
            diagnostics[key] = (
                previous if isinstance(previous, list) else []
            ) + current
    count = observed.get("agent_messages")
    if type(count) is int:
        previous_count = diagnostics.get("agent_messages")
        diagnostics["agent_messages"] = (
            previous_count if type(previous_count) is int else 0
        ) + count
    if observed.get("skill_item_seen") is True:
        diagnostics["skill_item_seen"] = True
    usage = observed.get("usage")
    diagnostics["usage"] = (
        usage if len(receipts) == 1 else merge_usage(diagnostics.get("usage"), usage)
    )


def merge_usage(first: JsonValue, second: JsonValue) -> JsonValue:
    if not isinstance(first, dict) or not isinstance(second, dict):
        return None
    first_total, second_total = first.get("total"), second.get("total")
    if not isinstance(first_total, dict) or not isinstance(second_total, dict):
        return None
    return {
        **second,
        "total": {
            key: value + other
            for key, value in first_total.items()
            if type(value) is int and type(other := second_total.get(key)) is int
        },
    }
