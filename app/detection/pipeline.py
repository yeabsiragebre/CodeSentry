"""Complete V0 pipeline integration.

This module provides the end-to-end integration path for the V0 local detection engine,
connecting all stages: extraction → filtering → features → scoring.
"""

from pydantic import BaseModel, Field

from .candidates import extract_candidates
from .features import FeatureSet, extract_features
from .filters import PreFilterResult, prefilter_candidate
from .models import Candidate
from .scoring import ScoreResult, score_candidate


class AnalysisResult(BaseModel):
    """Complete analysis result for a single candidate through the V0 pipeline.

    This preserves the outputs from each stage of the pipeline without
    duplicating information unnecessarily.
    """

    candidate: Candidate = Field(description="Original extracted candidate")
    filter_result: PreFilterResult = Field(description="Pre-filter decision and reasons")
    features: FeatureSet | None = Field(
        default=None,
        description="Extracted features (only if candidate survived filtering)",
    )
    score: ScoreResult | None = Field(
        default=None, description="Scoring result (only if candidate survived filtering)"
    )

    @property
    def survived_filtering(self) -> bool:
        """Check if the candidate survived pre-filtering."""
        return self.filter_result.accepted

    @property
    def is_high_confidence(self) -> bool:
        """Check if this is a high-confidence detection."""
        return self.score is not None and self.score.level == "high"


def analyze_content(content: str, source_path: str) -> list[AnalysisResult]:
    """Analyze source content through the complete V0 detection pipeline.

    This is the main integration function that connects all V0 stages:
    1. V0.3: Extract candidates
    2. V0.4: Pre-filter to remove obvious false positives
    3. V0.5: Extract features from surviving candidates
    4. V0.6: Score based on extracted features

    Args:
        content: Source code content to analyze
        source_path: Path to the source file (for context)

    Returns:
        List of AnalysisResult, one per extracted candidate
    """
    results = []

    # Stage 1: Extract candidates (V0.3)
    candidates = extract_candidates(content, source_path)

    for candidate in candidates:
        # Stage 2: Pre-filter (V0.4)
        filter_result = prefilter_candidate(candidate)

        # If rejected, record the filter result only
        if not filter_result.accepted:
            results.append(
                AnalysisResult(
                    candidate=candidate,
                    filter_result=filter_result,
                    features=None,
                    score=None,
                )
            )
            continue

        # Stage 3: Extract features (V0.5)
        features = extract_features(candidate)

        # Stage 4: Score (V0.6)
        score = score_candidate(features)

        # Record complete result
        results.append(
            AnalysisResult(
                candidate=candidate,
                filter_result=filter_result,
                features=features,
                score=score,
            )
        )

    return results
