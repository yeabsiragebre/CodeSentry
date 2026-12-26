"""Text sanitization for safe output."""

import html
import re


def safe_text(s: str, max_len: int = 1000) -> str:
    """Strip control characters and limit length for safe console output.

    Replaces control characters (including ESC, CR, LF-in-cells) and Unicode
    bidi overrides with "?". Truncates with "..." if over max_len.

    Args:
        s: Input string
        max_len: Maximum length before truncation

    Returns:
        Sanitized string safe for console output
    """
    # Replace control characters and bidi overrides
    # ESC = \x1b, CR = \r, LF = \n
    # Unicode bidi: \u202a-\u202e, \u2066-\u2069
    # \x00-\x1f includes all control chars including CR and LF
    pattern = r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]"
    sanitized = re.sub(pattern, "?", s)

    if len(sanitized) > max_len:
        return sanitized[:max_len] + "..."
    return sanitized


def csv_cell(s: str) -> str:
    """Neutralize CSV injection by prefixing dangerous characters.

    Prefixes a single quote when the value starts with =, +, -, @, tab, or CR.

    Args:
        s: Input string

    Returns:
        CSV-safe string
    """
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def html_escape(s: str) -> str:
    """Escape HTML special characters.

    Wrapper around html.escape for consistency.
    """
    return html.escape(s)
