"""Performance benchmark with 500+ candidates."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import analyze_content

print("STEP 6: Performance Benchmark (500+ candidates)")
print("=" * 80)

# Create synthetic test content with many candidates
test_content = ""
for i in range(150):
    test_content += f'API_KEY_{i} = "test_api_key_value_{i:04d}_abcdefghijklmnop"\n'
    test_content += f'TOKEN_{i} = "test_token_value_{i:04d}_1234567890abcdef"\n'
    test_content += f'SECRET_{i} = "test_secret_value_{i:04d}_zyxwvutsrqponmlk"\n'
    test_content += f'PASSWORD_{i} = "test_password_{i:04d}"\n'

print(f"Generated test content with ~{150 * 4} potential candidates")
print(f"Content length: {len(test_content)} bytes")
print()

# Warm-up run
_ = analyze_content(test_content, "benchmark.py")

# Actual benchmark
start = time.time()
results = analyze_content(test_content, "benchmark.py")
elapsed = time.time() - start

total_candidates = len(results)
surviving = len([r for r in results if r.survived_filtering])

print("Results:")
print(f"  Total candidates extracted: {total_candidates}")
print(f"  Survived filtering: {surviving}")
print(f"  Rejected by filter: {total_candidates - surviving}")
print(f"  Analysis time: {elapsed:.3f} seconds")
print(f"  Candidates per second: {total_candidates / elapsed:.1f}")
print(f"  Time per candidate: {(elapsed / total_candidates) * 1000:.2f} ms")
print()

# Estimate throughput
estimated_files_per_sec = 1 / elapsed if elapsed > 0 else float("inf")
print("Estimated throughput:")
print(f"  Files/second (if all files this size): {estimated_files_per_sec:.2f}")
print(f"  Can process ~{int(estimated_files_per_sec * 60)} files/minute")
print()

# Compare to V0.7 claim of "<1 second for 4 candidates"
v07_per_candidate = 1000 / 4  # 250ms per candidate claimed
actual_per_candidate = (elapsed / total_candidates) * 1000
print("Comparison to V0.7 report:")
print("  V0.7 claimed: ~250ms per candidate (4 in <1sec)")
print(f"  Actual measured: {actual_per_candidate:.2f}ms per candidate")
print(f"  Performance factor: {250 / actual_per_candidate:.2f}x")

if actual_per_candidate > 250:
    print("  WARNING: Slower than reported!")
elif actual_per_candidate < 100:
    print("  GOOD: Faster than reported")
else:
    print("  Consistent with V0.7 report")
