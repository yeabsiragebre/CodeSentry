"""Synthetic secrets as class attributes - NOT REAL CREDENTIALS."""


# SYNTHETIC TEST FIXTURE - Class attributes with synthetic credentials
class APIClient:
    """Example API client with hardcoded credentials."""

    api_key = "class_api_key_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6"  # Synthetic (not real)
    secret_token = "class_secret_token_9z8y7x6w5v4u3t2s1r0q9p8o7n6m5l4k"  # Synthetic (not real)

    def __init__(self):
        self.private_key = (
            "instance_private_key_f1e2d3c4b5a6978685746352413029180"  # Synthetic (not real)
        )
