import os
from datetime import datetime

import requests

# Get tokens from environment (support both single and multiple)
tokens_str = os.getenv("GITHUB_TOKENS", os.getenv("GITHUB_TOKEN", ""))
tokens = [t.strip() for t in tokens_str.split(",") if t.strip()]

if not tokens:
    print("❌ No GITHUB_TOKEN or GITHUB_TOKENS set in environment")
    exit(1)

# Check rate limit for each token
url = "https://api.github.com/rate_limit"
headers_base = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

print("=" * 80)
print("🔍 GITHUB API RATE LIMIT STATUS")
print("=" * 80)
print(f"Configured accounts: {len(tokens)}")

for i, token in enumerate(tokens, 1):
    headers = {**headers_base, "Authorization": f"Bearer {token}"}

    try:
        response = requests.get(url, headers=headers)

        print(f"\n--- Account {i} ---")

        if response.status_code == 200:
            data = response.json()

            # Core API
            core = data["resources"]["core"]
            print("📊 Core API:")
            print(f"   Remaining: {core['remaining']:,}")
            print(f"   Limit:     {core['limit']:,}")
            print(f"   Used:      {core['limit'] - core['remaining']:,}")
            reset_time = datetime.fromtimestamp(core["reset"]).strftime("%Y-%m-%d %H:%M:%S")
            print(f"   Resets at: {reset_time}")

            percent_remaining = (core["remaining"] / core["limit"]) * 100
            print(f"   Status:    {percent_remaining:.1f}% remaining")

            # Search API
            search = data["resources"]["search"]
            print("🔍 Search API:")
            print(f"   Remaining: {search['remaining']:,}")
            print(f"   Limit:     {search['limit']:,}")
            print(f"   Used:      {search['limit'] - search['remaining']:,}")
            reset_time = datetime.fromtimestamp(search["reset"]).strftime("%Y-%m-%d %H:%M:%S")
            print(f"   Resets at: {reset_time}")

            search_percent = (search["remaining"] / search["limit"]) * 100
            print(f"   Status:    {search_percent:.1f}% remaining")

        elif response.status_code == 401:
            print("❌ Authentication failed - invalid token")
        else:
            print(f"❌ Error: {response.status_code}")
            print(response.text)

    except Exception as e:
        print(f"❌ Error checking rate limit: {e}")

print(f"\n{'=' * 80}")
total_core_remaining = sum(
    requests.get(
        "https://api.github.com/rate_limit",
        headers={**headers_base, "Authorization": f"Bearer {t}"},
    ).json()["resources"]["core"]["remaining"]
    for t in tokens
)
print(f"Total Core API remaining across all accounts: {total_core_remaining:,}")
