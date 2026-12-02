from subprocess import SubprocessError
from typing import TypeVar, cast, get_args

from vector_prime.application.assessment.types.failure import (
    FailureDiagnostic,
    FailureReason,
    FailureStage,
    FailureType,
    NativeAssessmentStatus,
)
from vector_prime.application.submission.types.json import JsonValue


AssessmentError = TypeVar("AssessmentError", bound=Exception)


def evaluator_failure_name(error: Exception) -> str | None:
    if isinstance(
        error,
        (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            TimeoutError,
            SubprocessError,
        ),
    ):
        return type(error).__name__
    return None


def set_failure_stage(
    diagnostics: dict[str, JsonValue] | None, stage: FailureStage
) -> None:
    if diagnostics is not None:
        diagnostics["failure_stage"] = stage


def set_failure_reason(
    diagnostics: dict[str, JsonValue] | None, reason: FailureReason
) -> None:
    if diagnostics is not None:
        diagnostics["failure_reason"] = reason


def set_failure_status(diagnostics: dict[str, JsonValue] | None, status: str) -> None:
    if diagnostics is not None and status in get_args(NativeAssessmentStatus):
        diagnostics["native_turn_status"] = status


def safe_failure_type(name: str) -> FailureType:
    if name in get_args(FailureType):
        return cast(FailureType, name)
    return "UnknownError"


def attach_failure(
    error: AssessmentError,
    diagnostic: FailureDiagnostic,
    child_exit_code: int | None = None,
) -> AssessmentError:
    fields = cast(dict[str, JsonValue], dict(diagnostic))
    if child_exit_code is not None:
        fields["child_exit_code"] = child_exit_code
    error.__dict__["_assessment_failure"] = fields
    return error


def failure_fields(error: BaseException) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], error.__dict__.get("_assessment_failure", {}))
