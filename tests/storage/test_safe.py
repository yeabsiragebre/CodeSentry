"""Tests for text sanitization."""

from app.storage import safe


def test_safe_text_strips_esc():
    """Test ESC sequences are stripped."""
    text = "normal\x1b[31mred\x1b[0m"
    result = safe.safe_text(text)
    assert "\x1b" not in result
    assert result == "normal?[31mred?[0m"


def test_safe_text_strips_bidi_overrides():
    """Test Unicode bidi overrides are stripped."""
    text = "normal\u202aRTL\u202ctext"
    result = safe.safe_text(text)
    assert "\u202a" not in result
    assert "\u202c" not in result
    assert result == "normal?RTL?text"


def test_safe_text_strips_cr_lf():
    """Test CR and LF are stripped."""
    text = "line1\r\nline2\nline3"
    result = safe.safe_text(text)
    assert "\r" not in result
    assert "\n" not in result
    assert result == "line1??line2?line3"


def test_safe_text_truncates():
    """Test long strings are truncated."""
    text = "a" * 2000
    result = safe.safe_text(text, max_len=100)
    assert len(result) == 103
    assert result.endswith("...")


def test_safe_text_no_truncate_when_under_limit():
    """Test strings under limit are not truncated."""
    text = "a" * 50
    result = safe.safe_text(text, max_len=100)
    assert len(result) == 50
    assert not result.endswith("...")


def test_csv_cell_neutralizes_equals():
    """Test = is neutralized."""
    assert safe.csv_cell("=cmd|...") == "'=cmd|..."


def test_csv_cell_neutralizes_plus():
    """Test + is neutralized."""
    assert safe.csv_cell("+1") == "'+1"


def test_csv_cell_neutralizes_minus():
    """Test - is neutralized."""
    assert safe.csv_cell("-1") == "'-1"


def test_csv_cell_neutralizes_at():
    """Test @ is neutralized."""
    assert safe.csv_cell("@x") == "'@x"


def test_csv_cell_neutralizes_tab():
    """Test tab is neutralized."""
    assert safe.csv_cell("\tcmd") == "'\tcmd"


def test_csv_cell_neutralizes_cr():
    """Test CR is neutralized."""
    assert safe.csv_cell("\rcmd") == "'\rcmd"


def test_csv_cell_safe_values():
    """Test safe values are unchanged."""
    assert safe.csv_cell("normal") == "normal"
    assert safe.csv_cell("123") == "123"
    assert safe.csv_cell("") == ""


def test_html_escape_script():
    """Test <script> tags are escaped."""
    text = "<script>alert(1)</script>"
    result = safe.html_escape(text)
    assert "<script>" not in result
    assert "&lt;script&gt;" in result


def test_html_escape_quotes():
    """Test quotes are escaped."""
    text = 'onclick="alert(1)"'
    result = safe.html_escape(text)
    assert '"' not in result
    assert "&quot;" in result
