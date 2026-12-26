"""Tests for unified diff parser."""

from app.scanner.diff import extract_added_content, parse_unified_diff


def test_single_hunk_added_lines():
    """Test parsing single hunk with added lines."""
    patch = """--- a/test.py
+++ b/test.py
@@ -1,3 +1,5 @@
 def test():
+    api_key = "test_key_12345"
+    secret = "test_secret_67890"
     return True
"""
    result = parse_unified_diff(patch, "test.py")

    assert len(result.added_regions) == 1
    assert result.added_regions[0].line_start == 2
    assert result.added_regions[0].line_end == 3
    assert 'api_key = "test_key_12345"' in result.added_regions[0].content
    assert 'secret = "test_secret_67890"' in result.added_regions[0].content


def test_multiple_hunks():
    """Test parsing multiple hunks in one diff."""
    patch = """--- a/config.py
+++ b/config.py
@@ -5,2 +5,3 @@
 DATABASE_HOST = "localhost"
+DATABASE_PASSWORD = "secret123"

@@ -20,2 +21,3 @@
 API_URL = "https://api.example.com"
+API_KEY = "key_abc_def_123"

"""
    result = parse_unified_diff(patch, "config.py")

    assert len(result.added_regions) == 2
    assert result.added_regions[0].line_start == 6
    assert result.added_regions[1].line_start == 22


def test_line_number_accuracy():
    """Test that line numbers are exactly correct."""
    patch = """--- a/main.py
+++ b/main.py
@@ -10,5 +12,8 @@
 def main():
     print("Start")
+    # New configuration
+    config = load_config()
+    api_key = "new_key_12345"
     print("End")
     return 0
"""
    result = parse_unified_diff(patch, "main.py")

    assert len(result.added_regions) == 1
    region = result.added_regions[0]
    assert region.line_start == 14  # Line 12 + 2 (after "Start")
    assert region.line_end == 16
    assert "# New configuration" in region.content
    assert 'api_key = "new_key_12345"' in region.content


def test_removed_lines_not_extracted():
    """Test that removed lines are not included in added content."""
    patch = """--- a/auth.py
+++ b/auth.py
@@ -5,4 +5,3 @@
 def authenticate():
-    old_key = "old_secret_123"
+    new_key = "new_secret_456"
     return True
"""
    result = parse_unified_diff(patch, "auth.py")

    assert len(result.added_regions) == 1
    assert "new_secret_456" in result.added_regions[0].content
    assert "old_secret_123" not in result.added_regions[0].content


def test_context_lines_not_extracted():
    """Test that context lines are not included."""
    patch = """--- a/settings.py
+++ b/settings.py
@@ -10,3 +10,4 @@
 DEBUG = False
+API_TOKEN = "token_xyz_789"
 TIMEOUT = 30
"""
    result = parse_unified_diff(patch, "settings.py")

    assert len(result.added_regions) == 1
    assert "API_TOKEN" in result.added_regions[0].content
    assert "DEBUG = False" not in result.added_regions[0].content
    assert "TIMEOUT = 30" not in result.added_regions[0].content


def test_empty_patch():
    """Test handling of empty patch."""
    result = parse_unified_diff("", "test.py")

    assert len(result.added_regions) == 0
    assert not result.is_binary
    assert not result.is_deleted


def test_binary_file():
    """Test detection of binary file."""
    patch = """Binary files a/image.png and b/image.png differ"""

    result = parse_unified_diff(patch, "image.png")

    assert result.is_binary
    assert len(result.added_regions) == 0


def test_deleted_file():
    """Test detection of deleted file."""
    patch = """--- a/old_file.py
+++ /dev/null
@@ -1,5 +0,0 @@
-def old_function():
-    return True
"""
    result = parse_unified_diff(patch, "old_file.py")

    assert result.is_deleted
    assert result.old_path == "old_file.py"
    assert len(result.added_regions) == 0


def test_renamed_file_no_changes():
    """Test renamed file without content changes."""
    patch = """--- a/old_name.py
+++ b/new_name.py
"""
    result = parse_unified_diff(patch, "new_name.py")

    assert result.is_renamed
    assert result.old_path == "old_name.py"
    assert result.new_path == "new_name.py"
    assert len(result.added_regions) == 0


def test_renamed_file_with_changes():
    """Test renamed file with content changes (has patch)."""
    patch = """--- a/old_config.py
+++ b/new_config.py
@@ -1,2 +1,3 @@
 HOST = "localhost"
+PORT = 8080
"""
    result = parse_unified_diff(patch, "new_config.py")

    assert result.is_renamed
    assert result.old_path == "old_config.py"
    assert result.new_path == "new_config.py"
    assert len(result.added_regions) == 1
    assert "PORT = 8080" in result.added_regions[0].content


def test_new_file():
    """Test detection of new file."""
    patch = """--- /dev/null
+++ b/new_file.py
@@ -0,0 +1,3 @@
+def new_function():
+    api_key = "key_123"
+    return True
"""
    result = parse_unified_diff(patch, "new_file.py")

    assert not result.is_deleted
    assert result.new_path == "new_file.py"
    assert len(result.added_regions) == 1
    assert result.added_regions[0].line_start == 1
    assert "def new_function():" in result.added_regions[0].content


def test_no_newline_at_end_marker():
    """Test handling of 'No newline at end of file' marker."""
    patch = """--- a/test.py
+++ b/test.py
@@ -1,2 +1,3 @@
 def test():
+    key = "value"
     return True
\\ No newline at end of file
"""
    result = parse_unified_diff(patch, "test.py")

    assert len(result.added_regions) == 1
    assert 'key = "value"' in result.added_regions[0].content


def test_extract_added_content_convenience():
    """Test convenience function extract_added_content."""
    patch = """--- a/test.py
+++ b/test.py
@@ -1,2 +1,3 @@
 def test():
+    secret = "abc123"
     return True
"""
    regions = extract_added_content(patch, "test.py")

    assert len(regions) == 1
    content, line_start, line_end = regions[0]
    assert line_start == 2
    assert line_end == 2
    assert "secret" in content


def test_multiple_added_regions_same_hunk():
    """Test multiple separated added regions in same hunk."""
    patch = """--- a/app.py
+++ b/app.py
@@ -5,5 +5,7 @@
 def main():
+    key1 = "secret1"
     process()
+    key2 = "secret2"
     return 0
"""
    result = parse_unified_diff(patch, "app.py")

    assert len(result.added_regions) == 2
    assert result.added_regions[0].line_start == 6
    assert "key1" in result.added_regions[0].content
    assert result.added_regions[1].line_start == 8
    assert "key2" in result.added_regions[1].content


def test_hunk_header_variations():
    """Test different hunk header formats."""
    # Format: @@ -old_start,old_count +new_start,new_count @@
    # Sometimes count is omitted if it's 1
    patch = """--- a/test.py
+++ b/test.py
@@ -1 +1,2 @@
 original
+added
"""
    result = parse_unified_diff(patch, "test.py")

    assert len(result.added_regions) == 1
    assert result.added_regions[0].line_start == 2
    assert "added" in result.added_regions[0].content
