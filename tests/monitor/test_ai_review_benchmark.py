"""Safety and correctness checks for the synthetic-only benchmark harness."""

import json
import re
from collections import Counter

import httpx
import pytest

from fast_review import review as fast_review
from scripts.benchmark_ai_review import (
    _parse_response,
    evidence,
    issue_flags,
    local_decision,
    mask_ends,
    mask_prefix,
    run_mode,
)
from scripts.generate_ai_review_corpus_v2 import generate_rows


def test_v2_corpus_is_unique_balanced_and_template_split() -> None:
    rows = generate_rows(seed=91, per_class=120)
    assert len(rows) == len({row["candidate_value"] for row in rows})
    assert Counter(row["expected_class"] for row in rows) == {
        "credential_shaped_synthetic": 120,
        "negative_synthetic": 120,
    }
    positive_values = [
        row["candidate_value"]
        for row in rows
        if row["expected_class"] == "credential_shaped_synthetic"
    ]
    assert all(
        not re.search(
            r"synthetic|notvalid|do[_ -]?not[_ -]?use|invalid|test|dummy|placeholder|example|sample",
            value,
            re.I,
        )
        for value in positive_values
    )
    for class_name in {row["expected_class"] for row in rows}:
        split_counts = Counter(row["split"] for row in rows if row["expected_class"] == class_name)
        assert split_counts["development"] > 0
        assert split_counts["heldout_test"] > 0
    # Matching distributions prevent context, field, or provider from labeling a class.
    for column in ("provider_family", "field_name", "context_type"):
        distributions = {
            class_name: Counter(row[column] for row in rows if row["expected_class"] == class_name)
            for class_name in {row["expected_class"] for row in rows}
        }
        assert distributions["credential_shaped_synthetic"] == distributions["negative_synthetic"]
    templates = {}
    for row in rows:
        templates.setdefault(row["template_id"], row["split"])
        assert templates[row["template_id"]] == row["split"]


def test_mask_strategies_never_show_more_than_half() -> None:
    for value in ("", "x", "ab", "abcdefg", "abcdefgh"):
        for masker in (mask_prefix, mask_ends):
            masked = masker(value)
            assert len(masked.replace("[HIDDEN]", "")) == len(value) // 2


def test_evidence_does_not_transmit_hidden_text_and_counts_end_mask_correctly() -> None:
    value = "ghp_AaB3cD9eF7gH2jK4mN6pQ8rT0vW5xY1z"
    masked = mask_ends(value)
    info = evidence(value, masked, family="github", mask_strategy="ends")
    assert info["hidden_length"] == len(value) - len(masked.replace("[HIDDEN]", ""))
    hidden = info["hidden_character_classes"]
    assert hidden["letters"] + hidden["digits"] + hidden["symbols"] == info["hidden_length"]
    serialized = json.dumps(info)
    assert value not in serialized
    assert "[HIDDEN]" not in serialized


def test_local_rules_fail_obvious_placeholders_but_leave_ambiguous_unsure() -> None:
    assert local_decision("your_google_api_key_here", "google") == ("FAIL", "dummy_edge")
    assert local_decision("12345678901234567890", "generic")[0] == "FAIL"
    assert local_decision("opaque-but-unrecognized-shape", "generic") is None


def test_provider_prefix_does_not_hide_dummy_word_and_aws_identifier_is_not_a_secret() -> None:
    assert local_decision("AKIAYOUR_KEY_HERE", "aws") == ("FAIL", "dummy_edge")
    assert local_decision("AKIAA1B2C3D4A1B2", "aws") is None
    assert local_decision("AKIA7M2Q9X4P6R8S1T3V", "aws") == (
        "FAIL",
        "non_secret_identifier",
    )


@pytest.mark.parametrize(
    ("signal", "suffix", "reason"),
    [
        ("template", "<API_KEY>", "template_marker"),
        ("mask", "********", "mask_marker"),
        ("repeat", "aaaaaaaaaa", "repeat_pattern"),
        ("sequence", "abcdef", "sequence_pattern"),
        ("word", "_your_", "dummy_word"),
        ("dummy_edge", "_example", "dummy_edge"),
    ],
)
def test_six_signal_reasons_and_hidden_half_detection(
    signal: str, suffix: str, reason: str
) -> None:
    # The marker is fully in the concealed half for prefix masking.
    value = "Q8vR2mK9pT4xN7bC6dF3" + suffix
    masked = mask_prefix(value)
    assert suffix not in masked
    info = evidence(value, masked, family="generic")
    assert issue_flags(value)[signal] is True
    assert info[f"{signal}_signal"] is True
    assert local_decision(value, "generic") == ("FAIL", reason)
    assert info["total_length"] == len(value)
    assert "candidate_value" not in json.dumps(info)
    assert value not in json.dumps(info)


def test_evidence_includes_whole_value_metrics_and_each_region_flag() -> None:
    value = "Q8vR2mK9pT4xN7bC6dF3_dummy_aaaaaaaa"
    info = evidence(value, mask_prefix(value), family="generic")
    for field in (
        "total_length",
        "longest_repeated_character_run",
        "repeat_unit_length",
        "repeat_unit_coverage_fraction",
        "longest_sequence_run",
        "sequence_fraction",
        "template_marker_count",
        "mask_marker_count",
        "placeholder_word_token_count",
        "start_repeat_flag",
        "middle_repeat_flag",
        "end_repeat_flag",
        "start_sequence_flag",
        "middle_sequence_flag",
        "end_sequence_flag",
        "start_word_flag",
        "middle_word_flag",
        "end_word_flag",
    ):
        assert field in info


def _row(sample_id: str, expected: str, value: str) -> dict[str, str]:
    return {
        "sample_id": sample_id,
        "expected_class": expected,
        "subtype": "fixture",
        "template_id": sample_id,
        "provider_family": "generic",
        "field_name": "SECRET_KEY",
        "context_type": "assignment",
        "candidate_value": value,
        "split": "development",
    }


def test_benchmark_payload_is_synthetic_half_only_and_report_has_no_values(tmp_path) -> None:
    rows = [
        _row("a", "credential_shaped_synthetic", "Q8vR2mK9pT4xN7bC6dF3"),
        _row("b", "negative_synthetic", "your_key_here"),
    ]
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        body = json.loads(request.content)
        items = json.loads(body["messages"][1]["content"])["items"]
        serialized = json.dumps(items)
        assert "sample_id" not in serialized
        assert "expected_class" not in serialized
        assert "label_reason" not in serialized
        assert "Q8vR2mK9pT4xN7bC6dF3" not in serialized
        assert (
            len(items[0]["masked_fragment"].replace("[HIDDEN]", ""))
            <= len(rows[0]["candidate_value"]) // 2
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "index": items[0]["index"],
                                            "decision": "PASS",
                                            "reason_code": "opaque_secret_shape",
                                        },
                                        {
                                            "index": items[1]["index"],
                                            "decision": "FAIL",
                                            "reason_code": "placeholder_pattern",
                                        },
                                    ]
                                }
                            )
                        }
                    }
                ],
                "usage": {"total_tokens": 42},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    checkpoint = tmp_path / "checkpoint.json"
    first = run_mode(
        rows=rows,
        mode="half_features",
        api_key="synthetic-key",
        client=client,
        checkpoint=checkpoint,
        fingerprint_key="unit-test-hmac-key",
        batch_size=2,
    )
    second = run_mode(
        rows=rows,
        mode="half_features",
        api_key="synthetic-key",
        client=client,
        checkpoint=checkpoint,
        fingerprint_key="unit-test-hmac-key",
        batch_size=2,
    )
    client.close()
    assert requests == 1
    assert first["confusion"] == {"TP": 1, "FN": 0, "FP": 0, "TN": 1}
    assert second["api_calls"] == 0
    assert "Q8vR2mK9pT4xN7bC6dF3" not in checkpoint.read_text(encoding="utf-8")


def test_parser_rejects_missing_duplicate_extra_and_inconsistent_reason() -> None:
    cases = (
        [{"index": 0, "decision": "PASS", "reason_code": "provider_shape"}],
        [
            {"index": 0, "decision": "PASS", "reason_code": "provider_shape"},
            {"index": 0, "decision": "FAIL", "reason_code": "placeholder_pattern"},
        ],
        [
            {"index": 0, "decision": "PASS", "reason_code": "placeholder_pattern"},
            {"index": 1, "decision": "FAIL", "reason_code": "placeholder_pattern"},
        ],
    )
    for items in cases:
        response = httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.invalid"),
            json={"choices": [{"message": {"content": json.dumps({"items": items})}}]},
        )
        try:
            _parse_response(response, [0, 1])
        except ValueError:
            pass
        else:
            raise AssertionError("malformed model output must not be accepted")


@pytest.mark.parametrize("failure", ["429", "503", "timeout"])
def test_batch_retries_transient_provider_failures(failure: str, monkeypatch) -> None:
    row = _row("retry", "credential_shaped_synthetic", "Q8vR2mK9pT4xN7bC6dF3")
    attempts = 0
    monkeypatch.setattr("scripts.benchmark_ai_review.time.sleep", lambda _seconds: None)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1 and failure == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if attempts == 1:
            status = int(failure)
            return httpx.Response(status, headers={"Retry-After": "0"}, request=request)
        payload = json.loads(request.content)
        items = json.loads(payload["messages"][1]["content"])["items"]
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "index": items[0]["index"],
                                            "decision": "PASS",
                                            "reason_code": "opaque_secret_shape",
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = run_mode(
        rows=[row], mode="half_only", api_key="synthetic-key", client=client, batch_size=1
    )
    client.close()
    assert attempts == 2
    assert result["api_calls"] == 2
    assert result["errors"] == 0
    assert result["confusion"]["TP"] == 1


def test_model_reviews_local_fail_local_pass_and_ambiguous_rows() -> None:
    rows = [
        _row("local-fail", "negative_synthetic", "your_secret_here"),
        _row("needs-model", "credential_shaped_synthetic", "Q8vR2mK9pT4xN7bC6dF3"),
        {
            **_row("local-pass", "credential_shaped_synthetic", "ghp_A8bC7dE6fG5hJ4kL3mN2pQ1rS9tU"),
            "provider_family": "github",
        },
    ]
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        items = json.loads(json.loads(request.content)["messages"][1]["content"])["items"]
        assert len(items) == 3
        assert {item["provider_family"] for item in items} == {"generic", "github"}
        assert all(item["masked_fragment"] for item in items)
        assert all("n" in item["evidence"] for item in items)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "index": item["index"],
                                            "decision": (
                                                "FAIL"
                                                if "your_" in item["masked_fragment"]
                                                else "PASS"
                                            ),
                                            "reason_code": (
                                                "dummy_word"
                                                if "your_" in item["masked_fragment"]
                                                else "opaque_secret_shape"
                                            ),
                                        }
                                        for item in items
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = run_mode(
        rows=rows,
        mode="full_pipeline",
        api_key="synthetic-key",
        client=client,
        include_row_results=True,
    )
    client.close()
    assert calls == 1
    assert result["counts"]["PASS"] == 2
    assert result["counts"]["FAIL"] == 1
    outcomes = {row["sample_id"]: row for row in result["row_results"]}
    assert outcomes["local-fail"]["model_called"] is True
    assert outcomes["local-fail"]["decision"] == "FAIL"
    assert outcomes["needs-model"]["model_called"] is True
    assert outcomes["local-pass"]["local_decision"] == ("PASS", "provider_shape")
    assert outcomes["local-pass"]["model_called"] is True
    assert outcomes["local-pass"]["decision"] == "PASS"


def test_fast_review_accepts_exactly_50_dev_rows_and_sends_one_chunk() -> None:
    rows = [
        _row(f"V2-dev-{index:03}", "credential_shaped_synthetic", f"Opaque{index:03}Q8vR2mK9pT4x")
        for index in range(50)
    ]
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        payload = json.loads(request.content)
        items = json.loads(payload["messages"][1]["content"])["items"]
        assert len(items) == 50
        assert all(item["evidence"]["n"] > 0 for item in items)
        assert set(items[0]["evidence"]) == {
            "n",
            "rr",
            "ru",
            "sq",
            "tm",
            "mm",
            "pw",
            "id",
            "pm",
            "rf",
            "sf",
            "wf",
        }
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "index": item["index"],
                                            "decision": "PASS",
                                            "reason_code": "opaque_secret_shape",
                                        }
                                        for item in items
                                    ]
                                }
                            )
                        }
                    }
                ],
                "usage": {"total_tokens": 8123},
            },
        )

    logs: list[str] = []
    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = fast_review(rows, chunk=50, api_key="synthetic-key", client=client, log=logs.append)
    client.close()
    assert requests == 1
    assert result["input_rows"] == 50
    assert result["model_rows"] == 50
    assert result["tokens_reported"] == 8123
    assert result["errors"] == 0
    assert result["counts"]["PASS"] == 50
    assert result["model_quality"]["resolved_accuracy"] == 1.0
    assert result["model_quality"]["model_errors"] == 0
    assert any("FAST_REVIEW_START rows=50 chunk=50" in line for line in logs)
    assert any("api_calls=1 tokens=8123" in line for line in logs)


def test_fast_review_rejects_rows_outside_the_development_split() -> None:
    rows = [
        _row(f"V2-dev-{i}", "credential_shaped_synthetic", f"Opaque{i}0123456789AbCdEf")
        for i in range(50)
    ]
    rows[0]["split"] = "heldout_test"
    with pytest.raises(ValueError, match="only v2 synthetic development"):
        fast_review(rows, chunk=50, api_key="synthetic-key")
