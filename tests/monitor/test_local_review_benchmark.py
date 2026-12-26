import csv

from scripts.benchmark_local_review import evaluate


def test_benchmark_uses_production_classifier_and_reports_only_aggregate_counts(tmp_path):
    corpus = tmp_path / "corpus.csv"
    rows = [
        {
            "sample_id": "never-print-this-id",
            "expected_class": "credential_shaped_synthetic",
            "subtype": "provider_layout",
            "provider_family": "google",
            "field_name": "API_KEY",
            "context_type": "synthetic assignment",
            "candidate_value": "AIzaA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r",
            "split": "development",
        },
        {
            "sample_id": "never-print-this-either",
            "expected_class": "negative_synthetic",
            "subtype": "fixture",
            "provider_family": "anthropic",
            "field_name": "API_KEY",
            "context_type": "synthetic fixture",
            "candidate_value": "sk-ant-oat01-fixture-for-a-bot-sign-in",
            "split": "development",
        },
    ]
    with corpus.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    report = evaluate(corpus, "development")

    assert report["rows"] == 2
    assert report["confusion"] == {"TP": 1, "FN": 0, "FP": 0, "TN": 1}
    assert report["decisions"] == {"PASS": 1, "FAIL": 1, "UNSURE": 0}
    assert "candidate_value" not in repr(report)
    assert "never-print-this" not in repr(report)
