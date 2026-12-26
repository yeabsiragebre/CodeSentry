"""Tests for adapters."""

from app.detection.models import Candidate, ExtractionMethod
from app.detection.scoring import ScoreResult, SuspicionLevel
from app.storage.adapters import (
    analysis_result_to_finding,
    level_normalized,
    path_safe,
    variable_name_safe,
)


class FakeAnalysisResult:
    """Fake AnalysisResult for testing."""

    def __init__(self, candidate, score):
        self.candidate = candidate
        self.score = score


def test_variable_name_safe_valid():
    """Test valid variable names are kept."""
    assert variable_name_safe("my_var") == "my_var"
    assert variable_name_safe("Config.API_KEY") == "Config.API_KEY"
    assert variable_name_safe("array[0]") == "array[0]"
    assert variable_name_safe("var-name") == "var-name"


def test_variable_name_safe_invalid():
    """Test invalid variable names are rejected."""
    assert variable_name_safe("var with spaces") is None
    assert variable_name_safe("var<script>") is None
    assert variable_name_safe("x" * 101) is None
    assert variable_name_safe("") is None
    assert variable_name_safe(None) is None


def test_path_safe_truncate():
    """Test paths are truncated."""
    long_path = "a" * 2000
    result = path_safe(long_path, max_len=1000)
    assert len(result) == 1000


def test_path_safe_no_truncate():
    """Test short paths are not truncated."""
    short_path = "src/main.py"
    result = path_safe(short_path)
    assert result == short_path


def test_level_normalized():
    """Test level is normalized to uppercase."""
    assert level_normalized("high") == "HIGH"
    assert level_normalized("medium") == "MEDIUM"
    assert level_normalized("low") == "LOW"
    assert level_normalized("HIGH") == "HIGH"


def test_analysis_result_to_finding():
    """Test converting AnalysisResult to FindingRecord."""
    candidate = Candidate(
        value="fake_secret",
        context="code context",
        source_path="src/config.py",
        start_line=10,
        end_line=10,
        extraction_method=ExtractionMethod.ASSIGNMENT,
        variable_name="API_KEY",
    )

    score_result = ScoreResult(
        score=85.0,
        level=SuspicionLevel.HIGH,
        positive_evidence=["Strong pattern"],
        negative_evidence=[],
        rule_version="1.0",
    )

    analysis_result = FakeAnalysisResult(candidate, score_result)

    finding = analysis_result_to_finding(
        analysis_result,
        repo_id="repo123",
        commit_sha="a" * 40,
        detector_hash="hash123",
        evidence_json='{"positive": [], "negative": []}',
    )

    assert finding.repo_id == "repo123"
    assert finding.commit_sha == "a" * 40
    assert finding.path == "src/config.py"
    assert finding.line_start == 10
    assert finding.line_end == 10
    assert finding.level == "HIGH"
    assert finding.score == 85.0
    assert finding.rule_version == "1.0"
    assert finding.detector_hash == "hash123"
    assert finding.variable_name == "API_KEY"
    assert finding.extraction_method == "assignment"
    assert "fake_secret" not in finding.evidence_json
    assert "code context" not in finding.evidence_json


def test_analysis_result_to_finding_no_value_in_record():
    """Test FindingRecord contains no secret value or context."""
    candidate = Candidate(
        value="AKIAIOSFODNN7EXAMPLE",
        context='AWS_KEY = "AKIAIOSFODNN7EXAMPLE"',
        source_path="config.py",
        start_line=5,
        end_line=5,
        extraction_method=ExtractionMethod.ASSIGNMENT,
        variable_name="AWS_KEY",
    )

    score_result = ScoreResult(
        score=90.0,
        level=SuspicionLevel.HIGH,
        positive_evidence=["AWS pattern"],
        negative_evidence=[],
        rule_version="1.0",
    )

    analysis_result = FakeAnalysisResult(candidate, score_result)

    finding = analysis_result_to_finding(
        analysis_result, "repo1", "b" * 40, "hash1", '{"positive": ["AWS pattern"], "negative": []}'
    )

    # Convert finding to string representation
    finding_str = str(finding.__dict__)

    # Verify no secret value
    assert "AKIAIOSFODNN7EXAMPLE" not in finding_str

    # Verify structural data is present
    assert finding.path == "config.py"
    assert finding.line_start == 5
    assert finding.variable_name == "AWS_KEY"
