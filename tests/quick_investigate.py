"""Quick investigation of provider pattern matching."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, score_candidate

print("INVESTIGATION: Provider Pattern Matching Failure")
print("=" * 80)

# Test 1: AWS Fixture
print("\n1. AWS ACCESS KEY")
print("-" * 80)
content = 'AWS_ACCESS_KEY_ID = "SYNTHETIC_AKIAIOSFODNN7EXAMPLE"'
candidates = extract_candidates(content, "test.py")
if candidates:
    c = candidates[0]
    print(f"Fixture value: {c.value}")
    print("Expected pattern: ^AKIA[0-9A-Z]{16}$")
    aws_match = re.match(r"^AKIA[0-9A-Z]{16}$", c.value)
    print(f"Pattern matches: {aws_match is not None}")
    print("Why it fails: Value starts with 'SYNTHETIC_' which breaks ^AKIA anchor")

    features = extract_features(c)
    print(f"\nhas_provider_match: {features.provider_features.has_provider_match}")
    print(f"Provider matches: {len(features.provider_features.matches)}")

    score = score_candidate(features)
    print(f"\nScore: {score.score} / 100")
    print(f"Provider score contribution: {score.metadata['provider_score']} / 35")
    print(f"Level: {score.level}")

# Test 2: GitHub Token
print("\n\n2. GITHUB TOKEN")
print("-" * 80)
content = 'github_token = "ghp_SYNTHETIC_FAKE_GITHUB_TOKEN_12345678901234567890"'
candidates = extract_candidates(content, "test.py")
if candidates:
    c = candidates[0]
    print(f"Fixture value: {c.value}")
    print(f"Value length after 'ghp_': {len(c.value) - 4}")
    print("Expected pattern: ^ghp_[a-zA-Z0-9]{36}$")
    print("Expected length after 'ghp_': 36 characters")
    gh_match = re.match(r"^ghp_[a-zA-Z0-9]{36}$", c.value)
    print(f"Pattern matches: {gh_match is not None}")
    print(f"Why it fails: Length is {len(c.value) - 4} not 36, contains SYNTHETIC marker")

    features = extract_features(c)
    print(f"\nhas_provider_match: {features.provider_features.has_provider_match}")
    print(f"Provider matches: {len(features.provider_features.matches)}")

    score = score_candidate(features)
    print(f"\nScore: {score.score} / 100")
    print(f"Provider score contribution: {score.metadata['provider_score']} / 35")
    print(f"Level: {score.level}")

# Test 3: Stripe Key
print("\n\n3. STRIPE SECRET KEY")
print("-" * 80)
content = 'STRIPE_SECRET_KEY = "sk_test_SYNTHETIC_51234567890ABCDEFGHIJKLMNOP"'
candidates = extract_candidates(content, "test.py")
if candidates:
    c = candidates[0]
    print(f"Fixture value: {c.value}")
    print("Expected pattern: ^sk_(live|test)_[a-zA-Z0-9]{24,}$")
    stripe_match = re.match(r"^sk_(live|test)_[a-zA-Z0-9]{24,}$", c.value)
    print(f"Pattern matches: {stripe_match is not None}")

    if stripe_match:
        print("NOTE: Stripe pattern DOES match (allows 24+ chars)")

    features = extract_features(c)
    print(f"\nhas_provider_match: {features.provider_features.has_provider_match}")
    print(f"Provider matches: {len(features.provider_features.matches)}")
    if features.provider_features.matches:
        for m in features.provider_features.matches:
            print(f"  - {m.provider}: {m.secret_type} ({m.confidence})")

    score = score_candidate(features)
    print(f"\nScore: {score.score} / 100")
    print(f"Provider score contribution: {score.metadata['provider_score']} / 35")
    print(f"Structure score: {score.metadata['structure_score']} / 30")
    print(f"Value score: {score.metadata['value_score']} / 20")
    print(f"Level: {score.level}")

    print("\nPositive evidence:")
    for e in score.positive_evidence:
        print(f"  + {e}")

print("\n" + "=" * 80)
print("CONCLUSION")
print("=" * 80)
print("AWS: BROKEN - 'SYNTHETIC_' prefix prevents ^AKIA match")
print("GitHub: BROKEN - Length mismatch and SYNTHETIC marker")
print("Stripe: Check if it matches...")
