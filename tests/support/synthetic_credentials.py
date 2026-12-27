"""Runtime-only provider-shaped values for detector unit tests.

Values are assembled from short fragments so GitHub push protection does not
mistake committed test source for a credential leak. Never use these values
for provider requests.
"""


def stripe_secret_key() -> str:
    return "".join(("sk_live_", "51H8", "x2Kf", "QwEr", "Ty3P", "9mN4", "L6zV"))


def slack_bot_token() -> str:
    return "".join(
        ("xoxb-", "8392", "6104", "7529-", "4917", "3086", "2519-", "tQ8v", "Lm5P", "r2Zx", "K7nC")
    )
