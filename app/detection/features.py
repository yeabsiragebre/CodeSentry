"""Feature extraction for secret detection.

This module extracts deterministic features from candidate secrets to enable
evidence-based scoring. Features describe observable properties without
making classification decisions.
"""

import math
import re
from collections import Counter
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from .models import Candidate

# ============================================================================
# Length Buckets
# ============================================================================


class LengthBucket(StrEnum):
    """Length categories for candidate values."""

    EMPTY = "empty"  # 0
    VERY_SHORT = "very_short"  # 1-8
    SHORT = "short"  # 9-16
    MEDIUM = "medium"  # 17-32
    LONG = "long"  # 33-64
    VERY_LONG = "very_long"  # 65+


class CredentialCategory(StrEnum):
    """Categories of credential-related variable names."""

    API_KEY = "api_key"
    TOKEN = "token"
    SECRET = "secret"
    PASSWORD = "password"
    CREDENTIAL = "credential"
    AUTH = "auth"
    CERTIFICATE = "certificate"
    PRIVATE_KEY = "private_key"
    DATABASE_CREDENTIAL = "database_credential"
    UNKNOWN = "unknown"


# ============================================================================
# Feature Models
# ============================================================================


class ValueFeatures(BaseModel):
    """Features extracted from the candidate value itself."""

    length: int = Field(description="Length of the value")
    length_bucket: LengthBucket = Field(description="Categorized length")

    # Entropy
    shannon_entropy: float = Field(description="Shannon entropy of the value")

    # Character composition
    unique_character_count: int = Field(description="Number of unique characters")
    digit_ratio: float = Field(description="Ratio of digits (0-1)")
    uppercase_ratio: float = Field(description="Ratio of uppercase letters (0-1)")
    lowercase_ratio: float = Field(description="Ratio of lowercase letters (0-1)")
    symbol_ratio: float = Field(description="Ratio of symbols (0-1)")
    whitespace_ratio: float = Field(description="Ratio of whitespace (0-1)")

    # Character class checks
    contains_digits: bool = Field(description="Contains at least one digit")
    contains_uppercase: bool = Field(description="Contains at least one uppercase letter")
    contains_lowercase: bool = Field(description="Contains at least one lowercase letter")
    contains_symbols: bool = Field(description="Contains at least one symbol")

    # Pattern recognition
    is_hex_like: bool = Field(description="Looks like hexadecimal")
    is_base64_like: bool = Field(description="Looks like base64")
    is_uuid_like: bool = Field(description="Looks like a UUID")
    is_numeric_only: bool = Field(description="Contains only digits")
    is_alphabetic_only: bool = Field(description="Contains only letters")


class NameFeatures(BaseModel):
    """Features extracted from the variable/field name."""

    has_variable_name: bool = Field(description="Whether a variable name is present")
    is_credential_name: bool = Field(description="Name suggests a credential")
    credential_category: CredentialCategory = Field(description="Category of credential name")
    normalized_name: str | None = Field(default=None, description="Normalized variable name")


class ContextFeatures(BaseModel):
    """Features extracted from the surrounding context."""

    is_assignment: bool = Field(description="Extracted via assignment")
    is_function_argument: bool = Field(description="Extracted via function argument")
    is_dictionary_value: bool = Field(description="Extracted from dictionary")
    is_structured_field: bool = Field(description="Extracted from structured config")
    is_multiline: bool = Field(description="Spans multiple lines")

    # Context terms
    has_test_context: bool = Field(description="Context suggests test code")
    has_mock_context: bool = Field(description="Context suggests mock data")
    has_example_context: bool = Field(description="Context suggests example")
    has_documentation_context: bool = Field(description="Context suggests documentation")
    has_production_context: bool = Field(description="Context suggests production")
    has_development_context: bool = Field(description="Context suggests development")


class FileFeatures(BaseModel):
    """Features extracted from the file path."""

    file_extension: str = Field(description="File extension (e.g., .py, .json)")
    filename: str = Field(description="Base filename")

    is_config_file: bool = Field(description="Appears to be a configuration file")
    is_documentation_file: bool = Field(description="Appears to be documentation")
    is_test_file: bool = Field(description="Appears to be a test file")
    is_example_file: bool = Field(description="Appears to be an example file")
    is_env_file: bool = Field(description="Appears to be an environment file")


class ProviderMatch(BaseModel):
    """Information about a potential provider pattern match."""

    provider: str = Field(description="Provider name (e.g., AWS, Stripe, GitHub)")
    secret_type: str = Field(description="Type of secret (e.g., api_key, token)")
    matched: bool = Field(description="Whether a pattern matched")
    pattern_name: str | None = Field(default=None, description="Name of the matched pattern")
    confidence: str = Field(description="Match confidence level (weak/moderate/strong)")


class ProviderFeatures(BaseModel):
    """Features related to provider-specific patterns."""

    matches: list[ProviderMatch] = Field(
        default_factory=list, description="List of provider pattern matches"
    )
    has_provider_match: bool = Field(description="Whether any provider pattern matched")


class FeatureSet(BaseModel):
    """Complete feature set extracted from a candidate.

    This is a pure evidence extraction layer - it describes observable
    properties without making classification decisions.
    """

    value_features: ValueFeatures
    name_features: NameFeatures
    context_features: ContextFeatures
    file_features: FileFeatures
    provider_features: ProviderFeatures

    extraction_method: str = Field(description="Method used to extract the candidate")


# ============================================================================
# Value Feature Extraction
# ============================================================================


def calculate_shannon_entropy(value: str) -> float:
    """Calculate Shannon entropy of a string.

    Shannon entropy measures the information content of a string.
    Higher values indicate more randomness/unpredictability.

    Args:
        value: String to analyze

    Returns:
        Shannon entropy in bits per character (0.0 to ~log2(len(charset)))
    """
    if not value:
        return 0.0

    # Count character frequencies
    char_counts = Counter(value)
    length = len(value)

    # Calculate entropy
    entropy = 0.0
    for count in char_counts.values():
        probability = count / length
        entropy -= probability * math.log2(probability)

    return entropy


def get_length_bucket(length: int) -> LengthBucket:
    """Categorize a length into a bucket.

    Args:
        length: Length value

    Returns:
        Appropriate length bucket
    """
    if length == 0:
        return LengthBucket.EMPTY
    elif length <= 8:
        return LengthBucket.VERY_SHORT
    elif length <= 16:
        return LengthBucket.SHORT
    elif length <= 32:
        return LengthBucket.MEDIUM
    elif length <= 64:
        return LengthBucket.LONG
    else:
        return LengthBucket.VERY_LONG


def is_hex_like(value: str) -> bool:
    """Check if value looks like hexadecimal.

    Args:
        value: String to check

    Returns:
        True if the value looks like hexadecimal
    """
    if not value or len(value) < 8:
        return False

    # Check if it's all hex characters
    hex_pattern = re.compile(r"^[0-9a-fA-F]+$")
    return bool(hex_pattern.match(value))


def is_base64_like(value: str) -> bool:
    """Check if value looks like base64.

    Args:
        value: String to check

    Returns:
        True if the value looks like base64
    """
    if not value or len(value) < 8:
        return False

    # Base64 uses A-Z, a-z, 0-9, +, /, and = for padding
    base64_pattern = re.compile(r"^[A-Za-z0-9+/]+=*$")
    if not base64_pattern.match(value):
        return False

    # Base64 encoded strings have length divisible by 4 (after padding)
    # and typically have some variation in characters
    return len(value) % 4 == 0 and len(set(value.replace("=", ""))) > 4


def is_uuid_like(value: str) -> bool:
    """Check if value looks like a UUID.

    Args:
        value: String to check

    Returns:
        True if the value looks like a UUID
    """
    # UUID format: 8-4-4-4-12 hex digits with hyphens
    uuid_pattern = re.compile(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )
    return bool(uuid_pattern.match(value))


def extract_value_features(value: str) -> ValueFeatures:
    """Extract features from the candidate value.

    Args:
        value: Candidate value to analyze

    Returns:
        ValueFeatures object
    """
    length = len(value)

    # Calculate entropy
    entropy = calculate_shannon_entropy(value)

    # Count unique characters
    unique_chars = len(set(value))

    # Calculate character ratios
    digits = sum(1 for c in value if c.isdigit())
    uppercase = sum(1 for c in value if c.isupper())
    lowercase = sum(1 for c in value if c.islower())
    whitespace = sum(1 for c in value if c.isspace())
    # Symbols are everything else
    symbols = length - (digits + uppercase + lowercase + whitespace)

    # Compute ratios (handle zero length)
    digit_ratio = digits / length if length > 0 else 0.0
    uppercase_ratio = uppercase / length if length > 0 else 0.0
    lowercase_ratio = lowercase / length if length > 0 else 0.0
    symbol_ratio = symbols / length if length > 0 else 0.0
    whitespace_ratio = whitespace / length if length > 0 else 0.0

    # Character class checks
    contains_digits = digits > 0
    contains_uppercase = uppercase > 0
    contains_lowercase = lowercase > 0
    contains_symbols = symbols > 0

    # Pattern checks
    hex_like = is_hex_like(value)
    base64_like = is_base64_like(value)
    uuid_like = is_uuid_like(value)
    numeric_only = value.isdigit() if value else False
    alphabetic_only = value.isalpha() if value else False

    return ValueFeatures(
        length=length,
        length_bucket=get_length_bucket(length),
        shannon_entropy=entropy,
        unique_character_count=unique_chars,
        digit_ratio=digit_ratio,
        uppercase_ratio=uppercase_ratio,
        lowercase_ratio=lowercase_ratio,
        symbol_ratio=symbol_ratio,
        whitespace_ratio=whitespace_ratio,
        contains_digits=contains_digits,
        contains_uppercase=contains_uppercase,
        contains_lowercase=contains_lowercase,
        contains_symbols=contains_symbols,
        is_hex_like=hex_like,
        is_base64_like=base64_like,
        is_uuid_like=uuid_like,
        is_numeric_only=numeric_only,
        is_alphabetic_only=alphabetic_only,
    )


# ============================================================================
# Variable Name Feature Extraction
# ============================================================================

# Credential-related keywords by category
CREDENTIAL_KEYWORDS = {
    CredentialCategory.API_KEY: ["api_key", "apikey", "api"],
    CredentialCategory.TOKEN: [
        "token",
        "access_token",
        "refresh_token",
        "bearer",
        "jwt",
        "oauth",
    ],
    CredentialCategory.SECRET: [
        "secret",
        "client_secret",
        "secret_key",
        "signing_secret",
    ],
    CredentialCategory.PASSWORD: ["password", "passwd", "pwd"],
    CredentialCategory.CREDENTIAL: ["credential", "cred"],
    CredentialCategory.AUTH: ["auth", "authorization", "authentication"],
    CredentialCategory.CERTIFICATE: ["certificate", "cert"],
    CredentialCategory.PRIVATE_KEY: ["private_key", "privatekey"],
    CredentialCategory.DATABASE_CREDENTIAL: [
        "db_password",
        "database_password",
        "db_user",
        "connection_string",
    ],
}


def categorize_credential_name(variable_name: str) -> CredentialCategory:
    """Categorize a variable name by credential type.

    Args:
        variable_name: Variable name to categorize

    Returns:
        CredentialCategory enum value
    """
    if not variable_name:
        return CredentialCategory.UNKNOWN

    normalized = variable_name.lower().replace("-", "_")

    # Check in order of specificity (most specific first)
    # More specific patterns should be checked before generic ones
    check_order = [
        CredentialCategory.DATABASE_CREDENTIAL,
        CredentialCategory.PRIVATE_KEY,
        CredentialCategory.API_KEY,
        CredentialCategory.TOKEN,
        CredentialCategory.SECRET,
        CredentialCategory.CERTIFICATE,
        CredentialCategory.PASSWORD,
        CredentialCategory.AUTH,
        CredentialCategory.CREDENTIAL,
    ]

    for category in check_order:
        keywords = CREDENTIAL_KEYWORDS[category]
        if any(keyword in normalized for keyword in keywords):
            return category

    return CredentialCategory.UNKNOWN


def is_credential_name(variable_name: str | None) -> bool:
    """Check if a variable name suggests a credential.

    Args:
        variable_name: Variable name to check

    Returns:
        True if the name suggests a credential
    """
    if not variable_name:
        return False

    category = categorize_credential_name(variable_name)
    return category != CredentialCategory.UNKNOWN


def extract_name_features(variable_name: str | None) -> NameFeatures:
    """Extract features from the variable name.

    Args:
        variable_name: Variable or field name (may be None)

    Returns:
        NameFeatures object
    """
    has_name = variable_name is not None and len(variable_name) > 0

    if not has_name:
        return NameFeatures(
            has_variable_name=False,
            is_credential_name=False,
            credential_category=CredentialCategory.UNKNOWN,
            normalized_name=None,
        )

    # Normalize the name
    normalized = variable_name.lower().replace("-", "_")

    # Determine if it's a credential name
    is_cred = is_credential_name(variable_name)
    category = categorize_credential_name(variable_name)

    return NameFeatures(
        has_variable_name=True,
        is_credential_name=is_cred,
        credential_category=category,
        normalized_name=normalized,
    )


# ============================================================================
# Context Feature Extraction
# ============================================================================


def extract_context_features(candidate: Candidate) -> ContextFeatures:
    """Extract features from the candidate's context.

    Args:
        candidate: Candidate to analyze

    Returns:
        ContextFeatures object
    """
    from .models import ExtractionMethod

    # Extraction method checks
    is_assignment = candidate.extraction_method in [
        ExtractionMethod.ASSIGNMENT,
        ExtractionMethod.KEYWORD_ASSIGNMENT,
    ]
    is_function_arg = candidate.extraction_method == ExtractionMethod.FUNCTION_ARGUMENT
    is_dictionary = candidate.extraction_method == ExtractionMethod.DICTIONARY
    is_structured = candidate.extraction_method == ExtractionMethod.STRUCTURED_FIELD
    is_multiline = candidate.start_line < candidate.end_line

    # Analyze context text
    context_lower = candidate.context.lower()

    # Test/mock context
    has_test = any(
        marker in context_lower for marker in ["test", "tests", "testing", "unittest", "pytest"]
    )
    has_mock = any(marker in context_lower for marker in ["mock", "fixture", "stub"])

    # Example/documentation context
    has_example = any(marker in context_lower for marker in ["example", "sample", "demo"])
    has_doc = any(
        marker in context_lower
        for marker in ["documentation", "readme", "docstring", "comment", "doc"]
    )

    # Environment context
    has_prod = any(marker in context_lower for marker in ["production", "prod", "live"])
    has_dev = any(marker in context_lower for marker in ["development", "dev", "staging", "stage"])

    return ContextFeatures(
        is_assignment=is_assignment,
        is_function_argument=is_function_arg,
        is_dictionary_value=is_dictionary,
        is_structured_field=is_structured,
        is_multiline=is_multiline,
        has_test_context=has_test,
        has_mock_context=has_mock,
        has_example_context=has_example,
        has_documentation_context=has_doc,
        has_production_context=has_prod,
        has_development_context=has_dev,
    )


# ============================================================================
# File Path Feature Extraction
# ============================================================================


def extract_file_features(source_path: str) -> FileFeatures:
    """Extract features from the file path.

    Args:
        source_path: Path to the source file

    Returns:
        FileFeatures object
    """
    path = Path(source_path)
    filename = path.name
    extension = path.suffix

    filename_lower = filename.lower()
    path_str_lower = str(path).lower()

    # Config file detection
    is_config = any(
        marker in filename_lower for marker in ["config", "settings", "configuration", ".env"]
    ) or extension in [".ini", ".toml", ".yaml", ".yml", ".json", ".conf"]

    # Documentation file detection
    is_doc = any(
        marker in filename_lower for marker in ["readme", "doc", "documentation"]
    ) or extension in [".md", ".rst", ".txt"]

    # Test file detection
    is_test = any(marker in path_str_lower for marker in ["test", "tests", "__test__", "spec"])

    # Example file detection
    is_example = any(marker in path_str_lower for marker in ["example", "sample", "demo"])

    # Environment file detection
    is_env = filename_lower.startswith(".env")

    return FileFeatures(
        file_extension=extension,
        filename=filename,
        is_config_file=is_config,
        is_documentation_file=is_doc,
        is_test_file=is_test,
        is_example_file=is_example,
        is_env_file=is_env,
    )


# ============================================================================
# Provider Pattern Detection
# ============================================================================


def detect_provider_patterns(value: str) -> ProviderFeatures:
    """Detect provider-specific patterns in the value.

    This uses deterministic pattern matching against known credential structures.
    Does not make external API calls or validate credentials.

    Args:
        value: Candidate value to analyze

    Returns:
        ProviderFeatures object
    """
    matches = []

    # AWS Access Key pattern
    if re.match(r"^AKIA[0-9A-Z]{16}$", value):
        matches.append(
            ProviderMatch(
                provider="AWS",
                secret_type="access_key",
                matched=True,
                pattern_name="aws_access_key_id",
                confidence="strong",
            )
        )

    # GitHub Token patterns
    if re.match(r"^ghp_[a-zA-Z0-9]{36}$", value):
        matches.append(
            ProviderMatch(
                provider="GitHub",
                secret_type="personal_access_token",
                matched=True,
                pattern_name="github_pat",
                confidence="strong",
            )
        )
    elif re.match(r"^gho_[a-zA-Z0-9]{36}$", value):
        matches.append(
            ProviderMatch(
                provider="GitHub",
                secret_type="oauth_token",
                matched=True,
                pattern_name="github_oauth",
                confidence="strong",
            )
        )

    # Stripe API Key patterns
    if re.match(r"^sk_(live|test)_[a-zA-Z0-9]{24,}$", value):
        env = "live" if "_live_" in value else "test"
        matches.append(
            ProviderMatch(
                provider="Stripe",
                secret_type=f"secret_key_{env}",
                matched=True,
                pattern_name="stripe_secret_key",
                confidence="strong",
            )
        )
    elif re.match(r"^pk_(live|test)_[a-zA-Z0-9]{24,}$", value):
        env = "live" if "_live_" in value else "test"
        matches.append(
            ProviderMatch(
                provider="Stripe",
                secret_type=f"publishable_key_{env}",
                matched=True,
                pattern_name="stripe_publishable_key",
                confidence="moderate",
            )
        )

    # Slack Token patterns
    if re.match(r"^xoxb-[0-9]+-[0-9]+-[a-zA-Z0-9]+$", value):
        matches.append(
            ProviderMatch(
                provider="Slack",
                secret_type="bot_token",
                matched=True,
                pattern_name="slack_bot_token",
                confidence="strong",
            )
        )
    elif re.match(r"^xoxp-[0-9]+-[0-9]+-[0-9]+-[a-fA-F0-9]+$", value):
        matches.append(
            ProviderMatch(
                provider="Slack",
                secret_type="user_token",
                matched=True,
                pattern_name="slack_user_token",
                confidence="strong",
            )
        )

    # Generic API key structure (weak match)
    if re.match(r"^[a-zA-Z0-9_-]{32,}$", value) and len(value) >= 32:
        # Only add if no stronger match exists
        if not matches:
            matches.append(
                ProviderMatch(
                    provider="Generic",
                    secret_type="api_key",
                    matched=True,
                    pattern_name="generic_api_key",
                    confidence="weak",
                )
            )

    # PEM-encoded structure
    if "-----BEGIN" in value and "-----END" in value:
        matches.append(
            ProviderMatch(
                provider="Generic",
                secret_type="private_key",
                matched=True,
                pattern_name="pem_private_key",
                confidence="strong",
            )
        )

    return ProviderFeatures(
        matches=matches,
        has_provider_match=len(matches) > 0,
    )


# ============================================================================
# Main Feature Extraction
# ============================================================================


def extract_features(candidate: Candidate) -> FeatureSet:
    """Extract all features from a candidate.

    This is the main public API for feature extraction. It analyzes the
    candidate and returns a comprehensive set of evidence features without
    making classification decisions.

    Args:
        candidate: Candidate to extract features from

    Returns:
        FeatureSet with all extracted features
    """
    # Extract features from different aspects
    value_features = extract_value_features(candidate.value)
    name_features = extract_name_features(candidate.variable_name)
    context_features = extract_context_features(candidate)
    file_features = extract_file_features(candidate.source_path)
    provider_features = detect_provider_patterns(candidate.value)

    return FeatureSet(
        value_features=value_features,
        name_features=name_features,
        context_features=context_features,
        file_features=file_features,
        provider_features=provider_features,
        extraction_method=candidate.extraction_method.value,
    )
