"""Evidence redaction and fragment detection."""


def mask_context(context: str, secret_value: str) -> str:
    """Mask a secret value within its context.

    Replaces all occurrences of the secret value with [REDACTED].

    Args:
        context: The surrounding context containing the secret
        secret_value: The secret value to mask

    Returns:
        Context with secret value replaced by [REDACTED]
    """
    if not secret_value or not context:
        return context

    return context.replace(secret_value, "[REDACTED]")


def build_evidence(score_result) -> str:
    """Build evidence JSON from ScoreResult.

    Takes positive and negative evidence strings from ScoreResult and
    serializes them as JSON. Does not include any secret values or context.

    Args:
        score_result: ScoreResult from detection pipeline

    Returns:
        JSON string with evidence
    """
    import json

    evidence = {
        "positive": score_result.positive_evidence,
        "negative": score_result.negative_evidence,
    }

    return json.dumps(evidence)


def assert_no_value_fragments(text: str, value: str, window: int = 8) -> None:
    """Assert no fragments of the secret value appear in text.

    Checks if any window of consecutive characters from the value appears
    in the text. For values shorter than 12 characters, checks full match only.

    Args:
        text: Text to check (e.g., serialized finding)
        value: Secret value that should not appear
        window: Window size for fragment detection

    Raises:
        ValueError: If value or fragment is found in text
    """
    if not value or len(value) < 8:
        # For very short values, only check full match
        if value and value in text:
            raise ValueError("Secret value found in text")
        return

    # Check full value
    if value in text:
        raise ValueError("Secret value found in text")

    # Check fragments for values >= 12 characters
    if len(value) >= 12:
        for i in range(len(value) - window + 1):
            fragment = value[i : i + window]
            if fragment in text:
                raise ValueError(f"Secret fragment (length {window}) found in text at position {i}")
