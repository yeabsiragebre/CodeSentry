"""Synthetic secret passed to client initialization - NOT REAL CREDENTIALS."""

# SYNTHETIC TEST FIXTURE - Function arguments with realistic credential formats
client = SomeAPIClient(  # noqa: F821
    api_key="client_api_key_f1e2d3c4b5a69786857463524130291807"  # Synthetic (not real)
)

service = ExternalService(  # noqa: F821
    secret="service_secret_9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f"  # Synthetic (not real)
)
