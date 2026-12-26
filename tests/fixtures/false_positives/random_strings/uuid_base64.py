"""UUID-like and base64-like identifiers that are not secrets."""

import uuid

# These are UUIDs, not credentials
request_uuid = "550e8400-e29b-41d4-a716-446655440000"
user_id = "f47ac10b-58cc-4372-a567-0e02b2c3d479"
transaction_id = str(uuid.uuid4())

# Base64-encoded non-secret data
encoded_data = "VGhpcyBpcyBub3QgYSBzZWNyZXQganVzdCBlbmNvZGVkIHRleHQ="
