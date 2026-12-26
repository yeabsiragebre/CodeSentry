"""Tests for no AI requirement (N01)."""

import ast
from pathlib import Path

import pytest


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("N01")
def test_no_ai_imports():
    """No AI/LLM imports in production code."""
    project_root = Path(__file__).parent.parent.parent
    app_dir = project_root / "app"

    forbidden_imports = [
        "openai",
        "anthropic",
        "google.generativeai",
        "cohere",
        "huggingface",
        "transformers",
        "langchain",
        "llama",
    ]

    violations = []

    for py_file in app_dir.rglob("*.py"):
        try:
            content = py_file.read_text(encoding="utf-8")
            tree = ast.parse(content)

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        for forbidden in forbidden_imports:
                            if alias.name.startswith(forbidden):
                                violations.append(
                                    f"{py_file.relative_to(project_root)}: import {alias.name}"
                                )

                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        for forbidden in forbidden_imports:
                            if node.module.startswith(forbidden):
                                violations.append(
                                    f"{py_file.relative_to(project_root)}: from {node.module}"
                                )

        except Exception:
            # Skip files that can't be parsed
            continue

    assert not violations, "AI/LLM imports found:\n" + "\n".join(violations)
