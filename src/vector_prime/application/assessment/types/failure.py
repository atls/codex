from typing import Literal

from pydantic import ConfigDict, with_config
from typing_extensions import NotRequired, TypedDict


FAILURE_DIAGNOSTIC_PREFIX = "model-fit triage diagnostic: "


FailureStage = Literal[
    "input",
    "assessment",
    "sources",
    "prepare",
    "evaluator_launch",
    "skills_list",
    "thread_start",
    "turn_start",
    "turn_completion",
    "evaluator_response",
    "decision_validation",
    "child_process",
    "child_response",
]

FailureReason = Literal[
    "invalid_input",
    "source_unavailable",
    "skill_unavailable",
    "native_rpc_error",
    "turn_incomplete",
    "unexpected_tool",
    "missing_decision",
    "missing_skill_input",
    "timeout",
    "exception",
    "legacy_diagnostic",
    "invalid_child_response",
]

FailureType = Literal[
    "AppServerRPCError",
    "CalledProcessError",
    "KeyError",
    "OSError",
    "RuntimeError",
    "SourceUnavailable",
    "TimeoutError",
    "TimeoutExpired",
    "TypeError",
    "UnknownSpeedChange",
    "ValueError",
    "ValidationError",
    "UnknownError",
]

NativeAssessmentMethod = Literal[
    "initialize", "skills/list", "thread/start", "turn/start", "turn/completed"
]
NativeAssessmentStatus = Literal["failed", "interrupted"]


@with_config(ConfigDict(extra="forbid"))
class FailureDiagnostic(TypedDict):
    failure_stage: FailureStage
    failure_reason: FailureReason
    failure_type: FailureType
    rpc_method: NotRequired[NativeAssessmentMethod]
    rpc_code: NotRequired[int]
    native_turn_status: NotRequired[NativeAssessmentStatus]
