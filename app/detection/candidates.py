"""Candidate extraction from source code and diffs.

This module extracts potential secret candidates from source code content.
It implements high-recall extraction - false positives are acceptable at this stage.
Filtering happens in later pipeline stages.
"""

import re

from .models import Candidate, ExtractionMethod

# Configurable context window (lines before/after)
DEFAULT_CONTEXT_LINES = 3

# Credential-related keywords for variable/field names
CREDENTIAL_KEYWORDS = {
    "key",
    "api",
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "credential",
    "auth",
    "access",
    "private",
    "client_secret",
    "client_id",
    "bearer",
    "authorization",
    "jwt",
    "certificate",
    "cert",
    "encryption",
    "decrypt",
    "signing",
    "webhook",
    "connection",
    "database",
    "db",
    "redis",
    "session",
    "oauth",
}


def _is_credential_related(name: str) -> bool:
    """Check if a variable/field name is credential-related.

    Args:
        name: Variable or field name to check

    Returns:
        True if the name contains credential-related keywords
    """
    name_lower = name.lower()
    return any(keyword in name_lower for keyword in CREDENTIAL_KEYWORDS)


def _extract_context(lines: list[str], start_line: int, end_line: int, context_lines: int) -> str:
    """Extract context around a candidate.

    Args:
        lines: All lines in the file
        start_line: 1-based start line of candidate
        end_line: 1-based end line of candidate
        context_lines: Number of lines before/after to include

    Returns:
        Context string with surrounding lines
    """
    # Convert to 0-based indices
    start_idx = start_line - 1
    end_idx = end_line - 1

    # Calculate context window
    context_start = max(0, start_idx - context_lines)
    context_end = min(len(lines), end_idx + context_lines + 1)

    # Extract context lines
    context_list = lines[context_start:context_end]
    return "".join(context_list)


def _extract_quoted_value(text: str) -> str | None:
    """Extract a quoted string value.

    Args:
        text: Text that may contain a quoted string

    Returns:
        The unquoted value, or None if no quoted string found
    """
    # Try double quotes
    double_match = re.search(r'"([^"]*)"', text)
    if double_match:
        return double_match.group(1)

    # Try single quotes
    single_match = re.search(r"'([^']*)'", text)
    if single_match:
        return single_match.group(1)

    return None


def _extract_unquoted_value(text: str) -> str | None:
    """Extract an unquoted value after = or :.

    Args:
        text: Text that may contain an unquoted value

    Returns:
        The value, or None if not found
    """
    # Match value after = or : (for env-style or config)
    match = re.search(r"[=:]\s*([^\s#]+)", text)
    if match:
        value = match.group(1).strip()
        # Skip empty values
        if value and value not in ("", '""', "''"):
            return value
    return None


def _extract_assignment_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from assignment-style patterns.

    Detects patterns like:
    - API_KEY = "value"
    - token = 'value'
    - SECRET: value

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern: VARIABLE_NAME = "value" or VARIABLE_NAME: "value"
    # Also handles variations with/without spaces
    assignment_pattern = re.compile(
        r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[=:]\s*["\']?(.+?)["\']?\s*(?:#|$)', re.MULTILINE
    )

    for line_num, line in enumerate(lines, start=1):
        # Skip comments (but we'll still process lines that have trailing comments)
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith("//"):
            continue

        # Look for assignment pattern
        match = assignment_pattern.search(line)
        if match:
            var_name = match.group(1)

            # Check if variable name is credential-related
            if not _is_credential_related(var_name):
                continue

            # Extract the value (quoted or unquoted)
            value = _extract_quoted_value(line)
            if not value:
                value = _extract_unquoted_value(line)

            if value and len(value) > 0:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.ASSIGNMENT,
                        variable_name=var_name,
                        metadata={"line_content": line.strip()},
                    )
                )

    return candidates


def _extract_environment_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from environment-style assignments.

    Detects patterns like:
    - API_KEY=value
    - TOKEN = value
    - SECRET_KEY= value

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern: VARIABLE_NAME=value (with optional spaces)
    env_pattern = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)(?:\s*#|$)")

    for line_num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        match = env_pattern.match(stripped)
        if match:
            var_name = match.group(1)

            # Check if variable name is credential-related
            if not _is_credential_related(var_name):
                continue

            # Extract value
            value = _extract_quoted_value(line)
            if not value:
                value = _extract_unquoted_value(line)

            if value and len(value) > 0:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.ENVIRONMENT,
                        variable_name=var_name,
                        metadata={"line_content": line.strip()},
                    )
                )

    return candidates


def _extract_structured_field_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from structured configuration fields.

    Detects patterns in JSON, YAML, TOML, INI formats:
    - "api_key": "value"
    - api_key: value
    - api_key = "value"

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern for JSON-style: "field": "value"
    json_pattern = re.compile(r'"([^"]+)"\s*:\s*"([^"]*)"')

    # Pattern for YAML/TOML-style: field: value or field = value
    yaml_toml_pattern = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[=:]\s*(.+?)$")

    for line_num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue

        # Try JSON-style pattern
        json_match = json_pattern.search(line)
        if json_match:
            field_name = json_match.group(1)
            value = json_match.group(2)

            if _is_credential_related(field_name) and value:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.STRUCTURED_FIELD,
                        variable_name=field_name,
                        metadata={"line_content": line.strip(), "format": "json"},
                    )
                )
                continue

        # Try YAML/TOML-style pattern
        yaml_match = yaml_toml_pattern.match(stripped)
        if yaml_match:
            field_name = yaml_match.group(1)

            if _is_credential_related(field_name):
                # Extract value
                value = _extract_quoted_value(line)
                if not value:
                    value = _extract_unquoted_value(line)

                if value and len(value) > 0:
                    candidates.append(
                        Candidate(
                            source_path=source_path,
                            start_line=line_num,
                            end_line=line_num,
                            value=value,
                            context=_extract_context(lines, line_num, line_num, context_lines),
                            extraction_method=ExtractionMethod.STRUCTURED_FIELD,
                            variable_name=field_name,
                            metadata={"line_content": line.strip(), "format": "yaml/toml"},
                        )
                    )

    return candidates


def _extract_function_argument_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from function call arguments.

    Detects patterns like:
    - Client(api_key="value")
    - connect(token="value")
    - authenticate(secret="value")

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern: function(arg_name="value") or function(arg_name='value')
    func_pattern = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["\']([^"\']+)["\']')

    for line_num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue

        # Look for function call context (contains parentheses)
        if "(" not in line:
            continue

        # Find all keyword arguments
        for match in func_pattern.finditer(line):
            arg_name = match.group(1)
            value = match.group(2)

            if _is_credential_related(arg_name) and value:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.FUNCTION_ARGUMENT,
                        variable_name=arg_name,
                        metadata={"line_content": line.strip()},
                    )
                )

    return candidates


def _extract_dictionary_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from dictionary/object literals.

    Detects patterns like:
    - {"api_key": "value"}
    - {'token': 'value'}
    - config = {"secret": "value"}

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern for dictionary entries: "key": "value" or 'key': 'value'
    dict_pattern = re.compile(r'["\']([^"\']+)["\']\s*:\s*["\']([^"\']*)["\']')

    for line_num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue

        # Look for dictionary context (contains : and quotes)
        if ":" not in line or ('"' not in line and "'" not in line):
            continue

        # Find all dictionary entries
        for match in dict_pattern.finditer(line):
            key = match.group(1)
            value = match.group(2)

            if _is_credential_related(key) and value:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.DICTIONARY,
                        variable_name=key,
                        metadata={"line_content": line.strip()},
                    )
                )

    return candidates


def _extract_environ_bracket_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract candidates from os.environ["KEY"] style assignments.

    Detects patterns like:
    - os.environ["API_KEY"] = "value"
    - environ['TOKEN'] = 'value'

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern: environ["KEY"] = "value" or environ['KEY'] = 'value'
    environ_pattern = re.compile(
        r'environ\s*\[\s*["\']([^"\']+)["\']\s*\]\s*=\s*["\']([^"\']+)["\']'
    )

    for line_num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # Look for environ pattern
        match = environ_pattern.search(line)
        if match:
            key_name = match.group(1)
            value = match.group(2)

            if _is_credential_related(key_name) and value:
                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=line_num,
                        end_line=line_num,
                        value=value,
                        context=_extract_context(lines, line_num, line_num, context_lines),
                        extraction_method=ExtractionMethod.ENVIRONMENT,
                        variable_name=key_name,
                        metadata={"line_content": line.strip(), "pattern": "environ_bracket"},
                    )
                )

    return candidates


def _extract_pem_block_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract PEM-style block candidates.

    Detects patterns like:
    -----BEGIN ...-----
    ...content...
    -----END ...-----

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern for PEM block headers
    begin_pattern = re.compile(r"^-+BEGIN\s+([A-Z\s]+)-+")
    end_pattern = re.compile(r"^-+END\s+([A-Z\s]+)-+")

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        begin_match = begin_pattern.match(line)

        if begin_match:
            block_type = begin_match.group(1).strip()
            start_line = i + 1  # 1-based
            block_lines = [lines[i]]

            # Find the corresponding END marker
            j = i + 1
            found_end = False
            while j < len(lines):
                block_lines.append(lines[j])
                end_match = end_pattern.match(lines[j].strip())
                if end_match:
                    found_end = True
                    end_line = j + 1  # 1-based
                    break
                j += 1

            if found_end:
                # Extract the full block value
                block_value = "".join(block_lines).strip()

                candidates.append(
                    Candidate(
                        source_path=source_path,
                        start_line=start_line,
                        end_line=end_line,
                        value=block_value,
                        context=_extract_context(lines, start_line, end_line, context_lines),
                        extraction_method=ExtractionMethod.PEM_BLOCK,
                        variable_name=None,
                        metadata={
                            "block_type": block_type,
                            "line_count": end_line - start_line + 1,
                        },
                    )
                )

                i = j  # Skip to after the END marker

        i += 1

    return candidates


def _extract_multiline_string_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract multiline string candidates.

    Detects multiline strings that might contain credentials,
    such as triple-quoted strings with credential-related variable names.

    Args:
        content: File content
        source_path: Path to source file
        context_lines: Number of context lines to capture

    Returns:
        List of candidate secrets
    """
    candidates = []
    lines = content.splitlines(keepends=True)

    # Pattern for multiline string assignments with triple quotes
    multiline_start_pattern = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["\']{{3}}')

    i = 0
    while i < len(lines):
        line = lines[i]
        match = multiline_start_pattern.match(line)

        if match:
            var_name = match.group(1)

            # Check if variable name is credential-related
            if _is_credential_related(var_name):
                start_line = i + 1  # 1-based
                block_lines = [line]

                # Determine quote type
                if '"""' in line:
                    end_marker = '"""'
                else:
                    end_marker = "'''"

                # Find the ending quotes
                j = i + 1
                found_end = False
                while j < len(lines):
                    block_lines.append(lines[j])
                    if end_marker in lines[j]:
                        found_end = True
                        end_line = j + 1  # 1-based
                        break
                    j += 1

                if found_end and j - i > 1:  # Only if actually multiline
                    block_value = "".join(block_lines).strip()

                    candidates.append(
                        Candidate(
                            source_path=source_path,
                            start_line=start_line,
                            end_line=end_line,
                            value=block_value,
                            context=_extract_context(lines, start_line, end_line, context_lines),
                            extraction_method=ExtractionMethod.MULTILINE_BLOCK,
                            variable_name=var_name,
                            metadata={"line_count": end_line - start_line + 1},
                        )
                    )

                    i = j  # Skip to after the closing quotes

        i += 1

    return candidates


def extract_candidates(
    content: str,
    source_path: str,
    context_lines: int = DEFAULT_CONTEXT_LINES,
) -> list[Candidate]:
    """Extract all candidate secrets from source content.

    This is the main public API for candidate extraction. It applies
    multiple extraction methods and returns all found candidates.

    This extractor is designed for high recall - it will produce
    false positives, which are filtered in later pipeline stages.

    Args:
        content: Source file content
        source_path: Path to the source file
        context_lines: Number of context lines to include (default: 3)

    Returns:
        List of candidate secrets, deduplicated
    """
    candidates = []

    # Apply all extraction methods
    candidates.extend(_extract_assignment_candidates(content, source_path, context_lines))
    candidates.extend(_extract_environment_candidates(content, source_path, context_lines))
    candidates.extend(_extract_structured_field_candidates(content, source_path, context_lines))
    candidates.extend(_extract_function_argument_candidates(content, source_path, context_lines))
    candidates.extend(_extract_dictionary_candidates(content, source_path, context_lines))
    candidates.extend(_extract_environ_bracket_candidates(content, source_path, context_lines))
    candidates.extend(_extract_pem_block_candidates(content, source_path, context_lines))
    candidates.extend(_extract_multiline_string_candidates(content, source_path, context_lines))

    # Deduplicate candidates (same location, value, and variable name)
    # Preserve all extraction methods that matched as metadata
    dedup_map = {}
    for candidate in candidates:
        # Create key for deduplication (matching __hash__ logic)
        key = (
            candidate.source_path,
            candidate.start_line,
            candidate.end_line,
            candidate.value,
            candidate.variable_name,
        )

        if key in dedup_map:
            # Candidate already exists - merge extraction methods
            existing = dedup_map[key]
            existing_methods = existing.metadata.get(
                "extraction_methods", [existing.extraction_method.value]
            )
            if candidate.extraction_method.value not in existing_methods:
                existing_methods.append(candidate.extraction_method.value)
                existing.metadata["extraction_methods"] = existing_methods
        else:
            # First time seeing this candidate
            candidate.metadata["extraction_methods"] = [candidate.extraction_method.value]
            dedup_map[key] = candidate

    unique_candidates = list(dedup_map.values())

    # Sort by line number for consistency
    unique_candidates.sort(key=lambda c: (c.start_line, c.end_line, c.value))

    return unique_candidates
