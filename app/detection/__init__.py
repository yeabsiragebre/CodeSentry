"""Secret detection module."""

from .candidates import extract_candidates
from .features import FeatureSet, extract_features
from .filters import (
    compute_filter_statistics,
    format_filter_statistics,
    prefilter_candidate,
)
from .models import Candidate, ExtractionMethod, PreFilterResult
from .pipeline import AnalysisResult, analyze_content
from .scoring import (
    ScoreResult,
    SuspicionLevel,
    compute_score_statistics,
    format_score_statistics,
    score_candidate,
)

__all__ = [
    "extract_candidates",
    "prefilter_candidate",
    "extract_features",
    "score_candidate",
    "analyze_content",
    "compute_filter_statistics",
    "format_filter_statistics",
    "compute_score_statistics",
    "format_score_statistics",
    "Candidate",
    "ExtractionMethod",
    "PreFilterResult",
    "FeatureSet",
    "ScoreResult",
    "SuspicionLevel",
    "AnalysisResult",
]
