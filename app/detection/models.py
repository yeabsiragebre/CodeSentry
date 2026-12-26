"""Data models for secret detection.

This module defines the core data structures used throughout the detection pipeline.
"""

from enum import StrEnum

from pydantic import BaseModel, Field


class ExtractionMethod(StrEnum):
    """Method used to extract a candidate secret."""

    ASSIGNMENT = "assignment"
    KEYWORD_ASSIGNMENT = "keyword_assignment"
    STRUCTURED_FIELD = "structured_field"
    FUNCTION_ARGUMENT = "function_argument"
    DICTIONARY = "dictionary"
    MULTILINE_BLOCK = "multiline_block"
    PEM_BLOCK = "pem_block"
    ENVIRONMENT = "environment"


class Candidate(BaseModel):
    """A candidate secret extracted from source code.

    This represents a region of text that could potentially contain a secret.
    It does not make any determination about whether the value is actually
    a real secret - that is handled by later filtering and scoring stages.
    """

    source_path: str = Field(description="Path to the source file where this candidate was found")

    start_line: int = Field(ge=1, description="1-based line number where the candidate starts")

    end_line: int = Field(ge=1, description="1-based line number where the candidate ends")

    value: str = Field(description="The extracted candidate value")

    context: str = Field(description="Surrounding source text for context (configurable window)")

    extraction_method: ExtractionMethod = Field(
        description="The method used to extract this candidate"
    )

    variable_name: str | None = Field(
        default=None, description="Variable or field name associated with this candidate"
    )

    metadata: dict = Field(
        default_factory=dict,
        description="Additional extraction metadata (line content, parser info, etc)",
    )

    def __hash__(self) -> int:
        """Make Candidate hashable for deduplication.

        Excludes extraction_method so that the same credential found by
        multiple extraction strategies deduplicates to a single candidate.
        """
        return hash(
            (
                self.source_path,
                self.start_line,
                self.end_line,
                self.value,
                self.variable_name,
            )
        )

    def __eq__(self, other: object) -> bool:
        """Compare candidates for equality.

        Excludes extraction_method so that the same credential found by
        multiple extraction strategies deduplicates to a single candidate.
        """
        if not isinstance(other, Candidate):
            return False
        return (
            self.source_path == other.source_path
            and self.start_line == other.start_line
            and self.end_line == other.end_line
            and self.value == other.value
            and self.variable_name == other.variable_name
        )


class PreFilterResult(BaseModel):
    """Result of pre-filtering a candidate.

    This represents the outcome of applying cheap deterministic filters
    to a candidate secret. It preserves the original candidate and explains
    why it was accepted or rejected.
    """

    candidate: Candidate = Field(description="The original candidate being filtered")

    accepted: bool = Field(
        description="Whether the candidate survives pre-filtering and requires further analysis"
    )

    reasons: list[str] = Field(
        default_factory=list,
        description="Human-readable reasons for the filtering decision",
    )

    rejected_by: str | None = Field(
        default=None,
        description="The specific filter that rejected this candidate (if rejected)",
    )

    metadata: dict = Field(
        default_factory=dict,
        description="Additional filtering metadata",
    )
