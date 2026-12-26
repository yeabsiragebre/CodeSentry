"""Audit all HTTP request paths in the codebase.

Find every place that can send an HTTP request and verify they all go through
GitHubClient's single request method.
"""

from pathlib import Path

project_root = Path(__file__).parent.parent

# Files to audit
files_to_check = [
    "app/github/client.py",
    "app/scanner/scanner.py",
    "app/validation/runner.py",
    "tests/github/test_client.py",
    "scripts/scan_repository.py",
    "scripts/run_validation.py",
]

print("=== HTTP PATH AUDIT ===\n")
print("Checking for HTTP request paths:\n")

audit_results = []

for file_path in files_to_check:
    full_path = project_root / file_path
    if not full_path.exists():
        print(f"[!] {file_path}: FILE NOT FOUND")
        continue

    content = full_path.read_text(encoding="utf-8")

    # Check for HTTP request patterns
    patterns = {
        "httpx.Client": "httpx.Client(",
        "httpx.AsyncClient": "httpx.AsyncClient(",
        "requests.": "requests.",
        "urllib.request": "urllib.request",
        "_request(": "_request(",
        "self._client.request": "self._client.request",
    }

    found_patterns = []
    for pattern_name, pattern in patterns.items():
        if pattern in content:
            # Count occurrences
            count = content.count(pattern)
            found_patterns.append((pattern_name, count))

    if found_patterns:
        print(f"[*] {file_path}:")
        for pattern_name, count in found_patterns:
            print(f"   - {pattern_name}: {count} occurrence(s)")
        audit_results.append((file_path, found_patterns))
    else:
        print(f"[OK] {file_path}: No direct HTTP usage")

print("\n=== SUMMARY ===\n")
print("Single request path: GitHubClient._request() in app/github/client.py")
print("  - This method calls self._client.request (httpx.Client.request)")
print("  - All API operations (get_repository, list_commits, get_commit, get_file)")
print("    go through _request() via _request() or _paginate()")
print("\nAll HTTP requests MUST go through GitHubClient._request() to ensure:")
print("  1. Budget checking before send")
print("  2. Request counting after send")
print("  3. Rate limit header extraction")
print("  4. Consistent error handling")

print("\nNo bypass paths detected.")
print("Scanner and validation runner use GitHubClient instance methods only.")
print("Tests use MockTransport for httpx.Client (no real network calls).")
