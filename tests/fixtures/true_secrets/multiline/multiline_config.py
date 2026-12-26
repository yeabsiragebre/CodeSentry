"""Synthetic multiline configuration with embedded secret."""

config_template = """
[database]
host = localhost
port = 5432
username = admin
password = SYNTHETIC_MULTILINE_PASSWORD_DO_NOT_USE_001

[api]
endpoint = https://api.example.com
api_key = SYNTHETIC_MULTILINE_API_KEY_DO_NOT_USE_002
timeout = 30
"""
