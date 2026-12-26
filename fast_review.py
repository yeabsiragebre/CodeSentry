"""Fast, synthetic-only AI review wrapper used for development benchmark runs.

This module is deliberately not imported by CodeSentry's live scan path. It accepts
only v2 synthetic development rows and delegates masked-value requests to the
existing benchmark machinery.
"""

from __future__ import annotations

import argparse
import json
import os
from math import ceil
from pathlib import Path
from typing import Any

from scripts.benchmark_ai_review import (
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL,
    _balanced_sample,
    _load_rows,
    _read_env_key,
    local_decision,
    run_mode,
)


def _signal_miss_report(row_results: list[dict[str, Any]]) -> dict[str, Any]:
    report = {}
    for name in ("template", "mask", "repeat", "sequence", "word", "dummy_edge"):
        matching = [row for row in row_results if row["signals"][name]]
        local_misses = [
            row
            for row in matching
            if not (row["local_decision"] and row["local_decision"][0] == "FAIL")
        ]
        model_rows = [row for row in matching if row["model_called"]]
        model_misses = [row for row in model_rows if row["decision"] != "FAIL"]
        report[name] = {
            "rows_with_signal": len(matching),
            "local_misses": len(local_misses),
            "model_evaluated": len(model_rows),
            "model_misses": len(model_misses),
            "model_not_evaluated_local_fail": len(matching) - len(model_rows),
            "model_miss_decisions": {
                decision: sum(row["decision"] == decision for row in model_misses)
                for decision in ("PASS", "UNSURE", "ERROR")
            },
        }
    return report


def _decision_quality(row_results: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [row for row in row_results if row["decision"] in {"PASS", "FAIL", "UNSURE"}]
    resolved = [row for row in valid if row["decision"] in {"PASS", "FAIL"}]
    positives = [row for row in valid if row["expected_class"] == "credential_shaped_synthetic"]
    negatives = [row for row in valid if row["expected_class"] == "negative_synthetic"]
    tp = sum(row["decision"] == "PASS" for row in positives)
    fp = sum(row["decision"] == "PASS" for row in negatives)
    tn = sum(row["decision"] == "FAIL" for row in negatives)
    fn = sum(row["decision"] == "FAIL" for row in positives)
    resolved_positive = sum(
        row["expected_class"] == "credential_shaped_synthetic" for row in resolved
    )
    resolved_negative = sum(row["expected_class"] == "negative_synthetic" for row in resolved)
    return {
        "valid_model_decisions": len(valid),
        "model_errors": len(row_results) - len(valid),
        "resolved_decisions": len(resolved),
        "abstentions": sum(row["decision"] == "UNSURE" for row in valid),
        "confusion_on_resolved": {"TP": tp, "FP": fp, "TN": tn, "FN": fn},
        "resolved_accuracy": round((tp + tn) / len(resolved), 4) if resolved else None,
        "resolved_false_pass_rate": round(fp / resolved_negative, 4) if resolved_negative else None,
        "resolved_recall": round(tp / resolved_positive, 4) if resolved_positive else None,
        "coverage_of_valid_decisions": round(len(resolved) / len(valid), 4) if valid else None,
    }


def _local_baseline(rows: list[dict[str, str]]) -> dict[str, Any]:
    outcomes = []
    for row in rows:
        local = local_decision(row["candidate_value"], row["provider_family"])
        outcomes.append(
            {
                "expected_class": row["expected_class"],
                "decision": local[0] if local else "UNSURE",
            }
        )
    return _decision_quality(outcomes)


def review(
    rows: list[dict[str, str]],
    chunk: int = 50,
    *,
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
    endpoint: str = DEFAULT_ENDPOINT,
    timeout: float = 45.0,
    max_seconds: float = 1800.0,
    min_request_interval: float = 5.0,
    client=None,
    log=print,
) -> dict[str, Any]:
    """Review synthetic development rows in chunks no larger than ``chunk``.

    Every row is sent to the model, including values flagged by local rules. Local
    measurements are context only; the model decision determines PASS, FAIL, UNSURE.
    """
    if not 1 <= chunk <= 50:
        raise ValueError("fast_review chunk must be between 1 and 50")
    if not rows:
        raise ValueError("fast_review requires at least one development row")
    if any(
        row.get("split") != "development" or not row.get("sample_id", "").startswith("V2-")
        for row in rows
    ):
        raise ValueError("fast_review accepts only v2 synthetic development rows")
    if any(
        row.get("expected_class") not in {"credential_shaped_synthetic", "negative_synthetic"}
        for row in rows
    ):
        raise ValueError("fast_review received an unsupported synthetic class")

    key = api_key or os.getenv("GROQ_API_KEY", "") or _read_env_key(Path(".env"), "GROQ_API_KEY")
    if not key:
        raise ValueError("GROQ_API_KEY is not configured")
    local_fail_count = sum(
        (decision := local_decision(row["candidate_value"], row["provider_family"])) is not None
        and decision[0] == "FAIL"
        for row in rows
    )
    model_count = len(rows)
    chunks = ceil(model_count / chunk) if model_count else 0
    log(
        f"FAST_REVIEW_START rows={len(rows)} chunk={chunk} "
        f"local_fail={local_fail_count} model_queue={model_count} "
        f"chunks={chunks} model={model}"
    )

    result = run_mode(
        rows=rows,
        mode="half_features",
        api_key=key,
        model=model,
        endpoint=endpoint,
        batch_size=chunk,
        timeout=timeout,
        max_seconds=max_seconds,
        min_request_interval=min_request_interval,
        fingerprint_key=key,
        client=client,
        include_row_results=True,
    )
    row_results = result.pop("row_results")
    model_results = [row for row in row_results if row["model_called"]]
    model_counts = {
        decision: sum(row["decision"] == decision for row in model_results)
        for decision in ("PASS", "FAIL", "UNSURE", "ERROR")
    }
    log(
        "FAST_REVIEW_BATCH "
        f"batches={chunks} chunk={chunk} model_rows={model_count} "
        f"pass={model_counts['PASS']} fail={model_counts['FAIL']} "
        f"unsure={model_counts['UNSURE']} error={model_counts['ERROR']} "
        f"api_calls={result['api_calls']} tokens={result['tokens_reported']} "
        f"elapsed_seconds={result['elapsed_seconds']} "
        f"error_batches={result['error_batches_by_category']}"
    )
    result["input_rows"] = len(rows)
    result["model_rows"] = model_count
    result["chunk_size"] = chunk
    result["model_signal_misses"] = _signal_miss_report(row_results)
    result["local_signal_misses"] = _signal_miss_report(
        [
            {
                **row,
                "model_called": False,
                "decision": row["local_decision"][0] if row["local_decision"] else "UNSURE",
            }
            for row in row_results
        ]
    )
    result["model_quality"] = _decision_quality(row_results)
    result["local_baseline"] = _local_baseline(rows)
    result["row_results"] = row_results
    result["synthetic_only"] = True
    result["heldout_read_or_modified"] = False
    log(
        f"FAST_REVIEW_SUMMARY status={result['status']} rows={len(rows)} "
        f"model_rows={model_count} "
        f"final_pass={sum(row['decision'] == 'PASS' for row in row_results)} "
        f"final_fail={sum(row['decision'] == 'FAIL' for row in row_results)} "
        f"final_unsure={sum(row['decision'] == 'UNSURE' for row in row_results)} "
        f"final_error={sum(row['decision'] == 'ERROR' for row in row_results)}"
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus", type=Path, default=Path("data/evaluation/generated-v2/corpus.csv")
    )
    parser.add_argument("--sample-count", type=int, default=50)
    parser.add_argument(
        "--all-development",
        action="store_true",
        help="review every synthetic development row; held-out rows remain unused",
    )
    parser.add_argument("--chunk", type=int, default=50)
    parser.add_argument("--min-request-interval", type=float, default=5.0)
    parser.add_argument("--seed", type=int, default=8042026)
    parser.add_argument("--model", default=os.getenv("CODESENTRY_AI_REVIEW_MODEL", DEFAULT_MODEL))
    parser.add_argument(
        "--endpoint", default=os.getenv("CODESENTRY_AI_REVIEW_ENDPOINT", DEFAULT_ENDPOINT)
    )
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--max-seconds", type=float, default=1800.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    development = _load_rows(args.corpus, "development")
    if args.all_development:
        selected = development
    else:
        if args.sample_count != 50:
            parser.error("sample mode is fixed at exactly 50 development rows")
        selected = _balanced_sample(development, 50, args.seed)
    result = review(
        selected,
        chunk=args.chunk,
        model=args.model,
        endpoint=args.endpoint,
        timeout=args.timeout,
        max_seconds=args.max_seconds,
        min_request_interval=args.min_request_interval,
    )
    output = args.output or Path(
        "data/evaluation/fast-review-all-dev-report.json"
        if args.all_development
        else "data/evaluation/fast-review-50-dev-report.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"FAST_REVIEW_REPORT path={output} values_written=false")
    return 2 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
