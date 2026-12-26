"""Measure the production local-review rules against synthetic v2 fixtures only.

This tool never calls GitHub, an AI endpoint, SMTP, or provider APIs. By default
it evaluates only the development split and reports aggregate counts without
printing candidate values or sample IDs.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

if __package__ in {None, ""}:  # Direct ``python scripts/...`` execution.
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.monitor.local_review import LOCAL_REVIEW_RULES_VERSION, ReviewCandidate, classify_candidate

DEFAULT_CORPUS = Path("data/evaluation/generated-v2/corpus.csv")


def evaluate(corpus: Path, split: str) -> dict[str, object]:
    """Run the real production classifier on one synthetic corpus split."""
    with corpus.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {
            "sample_id",
            "expected_class",
            "subtype",
            "provider_family",
            "field_name",
            "context_type",
            "candidate_value",
            "split",
        }
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("Expected a synthetic v2 corpus with the required labeled columns")
        rows = [row for row in reader if row["split"] == split]

    if not rows:
        raise ValueError(f"No synthetic rows found for split {split!r}")

    confusion = Counter()
    by_subtype: dict[str, Counter] = {}
    for row in rows:
        expected_positive = row["expected_class"] == "credential_shaped_synthetic"
        field_name = row["field_name"] or "API_KEY"
        item = ReviewCandidate(
            repo_id="synthetic",
            commit_sha="0" * 40,
            path="synthetic/config.py",
            line_start=1,
            line_end=1,
            provider=row["provider_family"],
            variable_name=field_name,
            masked_context=f'{field_name} = "[REDACTED]"',
            value=row["candidate_value"],
        )
        decision, _reason = classify_candidate(item)
        bucket = ("positive" if expected_positive else "negative", decision)
        confusion[bucket] += 1
        subtype = by_subtype.setdefault(row["subtype"], Counter())
        subtype[bucket] += 1

    positives = sum(count for (kind, _decision), count in confusion.items() if kind == "positive")
    negatives = sum(count for (kind, _decision), count in confusion.items() if kind == "negative")
    tp = confusion[("positive", "PASS")]
    fp = confusion[("negative", "PASS")]
    fn = confusion[("positive", "FAIL")] + confusion[("positive", "UNSURE")]
    tn = confusion[("negative", "FAIL")]
    decided = tp + fp + tn + confusion[("positive", "FAIL")]
    return {
        "rules_version": LOCAL_REVIEW_RULES_VERSION,
        "split": split,
        "rows": len(rows),
        "expected_positive": positives,
        "expected_negative": negatives,
        "confusion": {"TP": tp, "FN": fn, "FP": fp, "TN": tn},
        "decisions": {
            decision: sum(
                count for (_kind, outcome), count in confusion.items() if outcome == decision
            )
            for decision in ("PASS", "FAIL", "UNSURE")
        },
        "false_pass_rate": round(fp / negatives, 4) if negatives else None,
        "recall": round(tp / positives, 4) if positives else None,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "coverage": round(decided / len(rows), 4) if rows else None,
        "by_subtype": {
            subtype: {
                decision: sum(
                    count for (_kind, outcome), count in counts.items() if outcome == decision
                )
                for decision in ("PASS", "FAIL", "UNSURE")
            }
            for subtype, counts in sorted(by_subtype.items())
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--split", choices=("development", "heldout_test"), default="development")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate(args.corpus, args.split)
    payload = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
        print(f"Wrote value-free local-review report: {args.output}")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
