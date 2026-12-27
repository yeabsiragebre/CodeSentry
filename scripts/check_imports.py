"""Check import rules using AST analysis."""

import argparse
import ast
import sys
from pathlib import Path


def get_imports(filepath):
    """Extract all imports from a Python file.

    Returns:
        dict mapping module to set of imported names
    """
    try:
        with open(filepath, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filepath)
    except Exception:
        return {}

    imports = {}  # module -> set of names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split(".")[0]
                if module not in imports:
                    imports[module] = set()
                imports[module].add("*")  # Plain import
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                parts = node.module.split(".")
                if len(parts) >= 2 and parts[0] == "app":
                    module = parts[1]
                else:
                    module = parts[0]

                if module not in imports:
                    imports[module] = set()

                # Extract imported names
                for alias in node.names:
                    imports[module].add(alias.name)

    return imports


def load_exceptions(root):
    """Load import exceptions from scripts/import_exceptions.txt."""
    exceptions = {}
    exceptions_file = root / "scripts" / "import_exceptions.txt"

    if not exceptions_file.exists():
        return exceptions

    with open(exceptions_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            # Skip comments and empty lines
            if not line or line.startswith("#"):
                continue

            # Parse: importing_file | imported_module | names | reason
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 3:
                importing_file = parts[0].replace("\\", "/")
                imported_module = parts[1]
                names = [n.strip() for n in parts[2].split(",")]

                # Extract just the top-level module (app.github.models -> github)
                if imported_module.startswith("app."):
                    top_level = imported_module.split(".")[1]
                    exceptions[importing_file] = (top_level, names)

    return exceptions


def check_rules(root=None):
    """Check import rules."""
    violations = []
    project_root = Path(root) if root else Path(__file__).parent.parent

    # Load exceptions
    exceptions = load_exceptions(project_root)

    # Rule 1: app/detection imports nothing from app.storage, app.github, app.history, app.scanner, app.sources, app.monitor
    detection_files = list((project_root / "app" / "detection").glob("*.py"))
    for file in detection_files:
        if file.name == "__init__.py":
            continue
        imports = get_imports(file)
        forbidden = {"storage", "github", "history", "scanner", "sources", "monitor"}
        for imp in imports:
            if imp in forbidden:
                violations.append(f"{file.relative_to(project_root)} imports {imp}")

    # Rule 2: app/storage and app/sources import nothing from app.github, app.history or app.monitor
    for dir_name in ["storage", "sources"]:
        dir_path = project_root / "app" / dir_name
        if not dir_path.exists():
            continue
        for file in dir_path.glob("*.py"):
            if file.name == "__init__.py":
                continue
            imports = get_imports(file)
            forbidden = {"github", "history", "monitor"}
            for imp in imports:
                if imp in forbidden:
                    # Check if this is an approved exception
                    rel_path = file.relative_to(project_root).as_posix()
                    if rel_path in exceptions and exceptions[rel_path][0] == imp:
                        # Verify names match exception
                        allowed_names = set(exceptions[rel_path][1])
                        imported_names = imports[imp]

                        # Check if imported names are subset of allowed names
                        if imported_names.issubset(allowed_names):
                            # This is an exception - print it but don't add to violations
                            print(f"EXCEPTION (owner-approved): {rel_path} imports {imp}")
                        else:
                            # Import names exceed exception
                            extra = imported_names - allowed_names
                            violations.append(
                                f"{file.relative_to(project_root)} imports {imp} with disallowed names: {extra}"
                            )
                    else:
                        violations.append(f"{file.relative_to(project_root)} imports {imp}")

    # Rule 3: app/github imports nothing from app.monitor
    github_files = list((project_root / "app" / "github").glob("*.py"))
    for file in github_files:
        if file.name == "__init__.py":
            continue
        imports = get_imports(file)
        if "monitor" in imports:
            violations.append(f"{file.relative_to(project_root)} imports monitor")

    # Rule 4: app/history imports nothing from app.github
    history_files = list((project_root / "app" / "history").glob("*.py"))
    for file in history_files:
        if file.name == "__init__.py":
            continue
        imports = get_imports(file)
        if "github" in imports:
            violations.append(f"{file.relative_to(project_root)} imports github")

    # Rule 5: nothing under app imports from scripts
    for file in (project_root / "app").rglob("*.py"):
        imports = get_imports(file)
        if "scripts" in imports:
            violations.append(f"{file.relative_to(project_root)} imports scripts")

    if violations:
        print("Import rule violations:")
        for v in violations:
            print(f"  {v}")
        return 1
    else:
        print("import rules hold")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(check_rules(root=args.root))
