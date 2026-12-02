"""CLI for one isolated Model Fit profile assessment."""

from __future__ import annotations

from vector_prime.infrastructure.adapters.codex.transport.assessment.types.runtime import (
    AssessmentRuntimeFactory,
)

from pathlib import Path
from vector_prime.application.assessment.types.catalog import ProfileCatalog
from vector_prime.application.assessment.types.request import ProfileAssessmentInput
from vector_prime.application.assessment.types.decision import AssessmentDecision
from vector_prime.application.submission.types.json import JsonValue
import argparse
import json
import subprocess
import sys
from typing import cast, get_args

from vector_prime.application.assessment.lifecycle import assess as assess_profile
from vector_prime.infrastructure.adapters.codex.sources import assessment_sources
from vector_prime.infrastructure.adapters.codex.assessment import native_evaluator
from vector_prime.infrastructure.adapters.codex.catalog import NativeCatalog
from vector_prime.application.assessment.exceptions.source_unavailable import (
    SourceUnavailable,
)
from vector_prime.application.assessment.helpers.decision import empty_decision
from vector_prime.application.assessment.request import validated_request
from vector_prime.application.assessment.helpers.failure import (
    safe_failure_type,
    set_failure_reason,
    set_failure_stage,
)
from vector_prime.application.assessment.types.failure import (
    FAILURE_DIAGNOSTIC_PREFIX,
    FailureDiagnostic,
    FailureReason,
    FailureStage,
    NativeAssessmentMethod,
    NativeAssessmentStatus,
)
from vector_prime.infrastructure.adapters.codex.transport.exceptions.rpc import (
    AppServerRPCError,
)
from pydantic import TypeAdapter
from vector_prime.application.assessment.types.provenance import (
    AssessedDecision,
    DecisionProvenance,
)


def assess(
    request: ProfileAssessmentInput,
    evaluator_model: str,
    evaluator_effort: str,
    timeout: int,
    source_bundle: tuple[str, ProfileCatalog | dict[str, dict[str, JsonValue]]]
    | None = None,
    diagnostics: dict[str, JsonValue] | None = None,
    *,
    codex_path: str = "codex",
    runtime_factory: AssessmentRuntimeFactory | None = None,
    skill_directory: Path | None = None,
) -> AssessmentDecision:
    if source_bundle is not None and isinstance(source_bundle[1], dict):
        source_bundle = (source_bundle[0], NativeCatalog(source_bundle[1]))
    sources: tuple[str, ProfileCatalog] | None = None
    if source_bundle is not None:
        source_text, catalog = source_bundle
        sources = (
            source_text,
            NativeCatalog(catalog) if isinstance(catalog, dict) else catalog,
        )
    return assess_profile(
        request,
        evaluator_model,
        evaluator_effort,
        timeout,
        sources,
        diagnostics,
        source_reader=assessment_sources,
        evaluator=native_evaluator(
            request, codex_path, runtime_factory, skill_directory
        ),
    )


def print_failure(
    error: Exception,
    diagnostics: dict[str, JsonValue] | None,
    *,
    include_details: bool,
    invalid_input: bool = False,
) -> None:
    prefix = (
        "model-fit triage input error" if invalid_input else "model-fit triage error"
    )
    print(f"{prefix}: {type(error).__name__}", file=sys.stderr)
    if not include_details or diagnostics is None:
        return
    stage = diagnostics.get("failure_stage", "assessment")
    reason = diagnostics.get("failure_reason", "exception")
    diagnostic: FailureDiagnostic = {
        "failure_stage": cast(FailureStage, stage),
        "failure_reason": cast(FailureReason, reason),
        "failure_type": safe_failure_type(type(error).__name__),
    }
    if isinstance(error, SourceUnavailable):
        diagnostic["failure_reason"] = "source_unavailable"
    elif isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        diagnostic["failure_reason"] = "timeout"
    elif isinstance(error, AppServerRPCError):
        diagnostic["failure_reason"] = "native_rpc_error"
        if error.method in get_args(NativeAssessmentMethod):
            diagnostic["rpc_method"] = cast(NativeAssessmentMethod, error.method)
        if type(error.code) is int:
            diagnostic["rpc_code"] = error.code
    status = diagnostics.get("native_turn_status")
    if status in get_args(NativeAssessmentStatus):
        diagnostic["native_turn_status"] = cast(NativeAssessmentStatus, status)
    print(FAILURE_DIAGNOSTIC_PREFIX + json.dumps(diagnostic), file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        "--evaluator-model",
        default="gpt-6.1-sol",
        help="Model used by the evaluator; active profile belongs in the JSON input",
    )
    parser.add_argument(
        "--effort",
        "--evaluator-effort",
        default="low",
        help="Evaluator reasoning effort",
    )
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--include-provenance", action="store_true")
    parser.add_argument(
        "--include-failure-diagnostics", action="store_true", help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    diagnostics: dict[str, JsonValue] | None = (
        {} if args.include_provenance or args.include_failure_diagnostics else None
    )
    set_failure_stage(diagnostics, "input")
    try:
        request = json.load(sys.stdin)
        _, active, _, _ = validated_request(request)
    except (ValueError, TypeError) as error:
        set_failure_reason(diagnostics, "invalid_input")
        print_failure(
            error,
            diagnostics,
            include_details=args.include_failure_diagnostics,
            invalid_input=True,
        )
        return 2
    set_failure_stage(diagnostics, "assessment")
    try:
        result = assess(
            request, args.model, args.effort, args.timeout, diagnostics=diagnostics
        )
    except (
        OSError,
        ValueError,
        RuntimeError,
        TimeoutError,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
    ) as error:
        print_failure(
            error, diagnostics, include_details=args.include_failure_diagnostics
        )
        message = (
            "A required assessment source is unavailable"
            if isinstance(error, SourceUnavailable)
            else "Triage did not return a validated decision"
        )
        result = empty_decision(active, "unknown", message)
    output: AssessmentDecision | AssessedDecision = result
    if (
        args.include_provenance
        and diagnostics is not None
        and "decision_origin" in diagnostics
    ):
        provenance = {
            key: diagnostics[key]
            for key in ("decision_origin", "work_relation")
            if key in diagnostics
        }
        verified = TypeAdapter(DecisionProvenance).validate_python(
            provenance, strict=True
        )
        output = {**result, "provenance": verified}
    print(json.dumps(output, ensure_ascii=False))
    return 0 if result["decision"] != "unknown" else 1


if __name__ == "__main__":
    sys.exit(main())
