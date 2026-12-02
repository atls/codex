"""Run and verify the local Vector Prime CLI subprocess."""

import json
import re
import subprocess
import sys
from pydantic import TypeAdapter, ValidationError
from vector_prime.application.assessment.types.provenance import (
    AssessedDecision,
    DecisionProvenance,
)

from vector_prime.application.assessment.decoding import decode_decision
from vector_prime.application.assessment.decision import RECOMMENDATIONS
from vector_prime.application.assessment.exceptions.source_unavailable import (
    SourceUnavailable,
)
from vector_prime.application.assessment.exceptions.unknown_speed_change import (
    UnknownSpeedChange,
)
from vector_prime.application.assessment.helpers.failure import (
    attach_failure,
    safe_failure_type,
)
from vector_prime.application.assessment.types.decision import AssessmentDecision
from vector_prime.application.assessment.types.failure import (
    FAILURE_DIAGNOSTIC_PREFIX,
    FailureDiagnostic,
)
from vector_prime.application.assessment.types.request import ProfileAssessmentInput


MAX_DIAGNOSTIC_LENGTH = 1024
FAILURE_DIAGNOSTIC = TypeAdapter(FailureDiagnostic)
LEGACY_DIAGNOSTIC = re.compile(
    r"(?m)^model-fit triage (?:input )?error: ([A-Za-z][A-Za-z0-9_]{0,100})$"
)
FAILURE_EXCEPTIONS = {
    "SourceUnavailable": SourceUnavailable,
    "TimeoutError": TimeoutError,
    "UnknownSpeedChange": UnknownSpeedChange,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "RuntimeError": RuntimeError,
    "OSError": OSError,
    "CalledProcessError": RuntimeError,
    "TimeoutExpired": TimeoutError,
}


def read_failure(stderr: str) -> FailureDiagnostic | None:
    records = [
        line.removeprefix(FAILURE_DIAGNOSTIC_PREFIX)
        for line in stderr.splitlines()
        if line.startswith(FAILURE_DIAGNOSTIC_PREFIX)
    ]
    if len(records) != 1 or len(records[0]) > MAX_DIAGNOSTIC_LENGTH:
        return None
    try:
        return FAILURE_DIAGNOSTIC.validate_json(records[0], strict=True)
    except ValidationError:
        return None


def triage(request: ProfileAssessmentInput) -> AssessmentDecision | AssessedDecision:
    try:
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "vector_prime.entrypoints.cli.assess",
                "--timeout",
                "45",
                "--include-provenance",
                "--include-failure-diagnostics",
            ],
            input=json.dumps(request, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=75,
        )
    except (OSError, subprocess.SubprocessError) as error:
        attach_failure(
            error,
            {
                "failure_stage": "child_process",
                "failure_reason": (
                    "timeout"
                    if isinstance(error, subprocess.TimeoutExpired)
                    else "exception"
                ),
                "failure_type": safe_failure_type(type(error).__name__),
            },
        )
        raise
    if process.returncode != 0:
        legacy = LEGACY_DIAGNOSTIC.search(process.stderr)
        diagnostic = read_failure(process.stderr)
        if diagnostic is not None or legacy is not None:
            if legacy is not None:
                failure_type = legacy.group(1)
                if diagnostic is None:
                    diagnostic = {
                        "failure_stage": "child_response",
                        "failure_reason": "legacy_diagnostic",
                        "failure_type": safe_failure_type(failure_type),
                    }
            else:
                assert diagnostic is not None
                failure_type = diagnostic["failure_type"]
            error_type = FAILURE_EXCEPTIONS.get(failure_type, RuntimeError)
            raise attach_failure(
                error_type("Assessment CLI did not return a verified allocation"),
                diagnostic,
                process.returncode,
            )
    try:
        return read_result(process, request)
    except (ValueError, KeyError, TypeError) as error:
        attach_failure(
            error,
            {
                "failure_stage": "child_response",
                "failure_reason": "invalid_child_response",
                "failure_type": safe_failure_type(type(error).__name__),
            },
            process.returncode,
        )
        raise


def read_result(
    process: subprocess.CompletedProcess[str], request: ProfileAssessmentInput
) -> AssessmentDecision | AssessedDecision:
    result = json.loads(process.stdout)
    if not isinstance(result, dict) or result.get("decision") not in RECOMMENDATIONS | {
        "keep",
        "unknown",
    }:
        raise ValueError("Triage returned an invalid decision")
    for field in ("model", "effort", "speed"):
        if result.get(f"active_{field}") != request["active_profile"][field]:
            raise ValueError("Triage changed the active profile")
    if process.returncode not in (0, 1) or (process.returncode == 1) != (
        result["decision"] == "unknown"
    ):
        raise ValueError("Triage exit status contradicts its decision")
    decision = decode_decision(
        {key: value for key, value in result.items() if key != "provenance"}
    )
    if "provenance" not in result:
        return decision
    provenance = TypeAdapter(DecisionProvenance).validate_python(
        result["provenance"], strict=True
    )
    return {**decision, "provenance": provenance}
