"""Synthetic Stripe-style API keys - NOT REAL CREDENTIALS."""

# SYNTHETIC TEST FIXTURE - Stripe keys with correct structural format
# Real Stripe keys follow: sk_(live|test)_[a-zA-Z0-9]{24,} and pk_(live|test)_[a-zA-Z0-9]{24,}
# These use properly formatted examples for testing pattern detection

STRIPE_SECRET_KEY = "sk_test_51H8x2KfQwErTy3P9mN4L6zVaBcDeFgHiJkLmNoPqRsTuVwXyZ"  # Synthetic test key (56 chars after prefix)
STRIPE_PUBLISHABLE_KEY = (
    "pk_test_51H8x2KfQwErTy3P9mN4L6zVaBcDeFgHiJkLmNoPqRsTuVwXyZ"  # Synthetic publishable key
)
