from app.detection.filters import is_placeholder_value
from app.detection.models import Candidate, ExtractionMethod
from app.monitor.precision import classify_public_candidate, iter_provider_matches


def _candidate(value: str) -> Candidate:
    return Candidate(
        source_path="config.py",
        start_line=1,
        end_line=1,
        value=value,
        context=f'API_KEY = "{value}"',
        extraction_method=ExtractionMethod.ASSIGNMENT,
        variable_name="API_KEY",
        metadata={},
    )


def test_provider_shaped_dummy_examples_are_filtered():
    values = (
        "sk-proj-PACKTESTDUMMYPROVIDERKEY0123456789abcdefghij",
        "sk-ant-oat01-AAAAAAAAAAAAAAAAAAAAAAAA",
        "AKIA0123456789ABCDEFQ0FOQVJZ",
        "[REDACTED:aws-access-key-id]",
        "your_supabase_service_role_key",
    )
    for value in values:
        assert is_placeholder_value(value), value
        assert classify_public_candidate(_candidate(value)) is None, value
        assert list(iter_provider_matches(value)) == [], value


def test_provider_prefixes_alone_do_not_make_values_placeholders():
    values = (
        "sk-proj-a8F2k9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg",
        "sk-ant-oat01-a8F2k9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg",
    )
    for value in values:
        assert not is_placeholder_value(value), value
    assert list(iter_provider_matches(values[0])) == [
        ("OpenAI key", "OpenAI", values[0], 0, len(values[0]))
    ]
    assert list(iter_provider_matches(values[1])) == [
        ("Anthropic key", "Anthropic", values[1], 0, len(values[1]))
    ]


def test_provider_lookalike_code_and_fixture_values_are_not_public_findings():
    values = (
        "sk-button-with-a-really-long-kebab-case-name",
        "sk-ant-oat01-fixture-for-a-bot-sign-in",
        "GEMINI_API_KEY is not set",
        "API_KEY",
    )
    for value in values:
        assert classify_public_candidate(_candidate(value)) is None, value
        assert list(iter_provider_matches(value)) == [], value


def test_provider_fixture_is_rejected_but_opaque_anthropic_shape_is_preserved():
    fixture = "sk-ant-oat01-fixture-for-a-bot-sign-in"
    opaque = "sk-ant-oat01-a8F2k9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg"
    assert is_placeholder_value(fixture)
    assert not is_placeholder_value(opaque)
    assert classify_public_candidate(_candidate(fixture)) is None
    assert classify_public_candidate(_candidate(opaque)) == ("Anthropic key", "Anthropic")


def test_aws_access_key_id_is_not_rejected_as_a_generic_identifier():
    candidate = _candidate("AKIA7M2Q9X4P6R8S1T3V")
    candidate = candidate.model_copy(
        update={
            "variable_name": "AWS_ACCESS_KEY_ID",
            "context": f'AWS_ACCESS_KEY_ID = "{candidate.value}"',
        }
    )

    assert classify_public_candidate(candidate) == ("AWS access key", "AWS")


def test_credential_labels_and_template_instructions_are_not_values():
    values = (
        "your google api key",
        "YOUR_GOOGLE_API_KEY",
        "<google api key>",
        "${GOOGLE_API_KEY}",
        "insert your supabase service role key here",
        "your client secret",
        "[REDACTED:aws-access-key-id]",
        "GITHUB_TOKEN",
        "your GitHub personal access token",
        "AZURE_STORAGE_ACCOUNT_KEY",
        "your database password",
        "insert your webhook secret here",
        "{{JWT_SIGNING_KEY}}",
        "redis password",
        "sendgrid api key",
        "your database connection string",
        "enter your cloud storage access token here",
        "replace with your payment provider secret",
        "MAILGUN_API_TOKEN",
    )
    for value in values:
        assert is_placeholder_value(value), value
        assert classify_public_candidate(_candidate(value)) is None, value
        assert list(iter_provider_matches(value)) == [], value


def test_credential_words_inside_long_values_are_not_enough_to_reject():
    values = (
        "a8F2githubToken9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg",
        "sk-proj-a8F2contest9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg",
    )
    for value in values:
        assert not is_placeholder_value(value), value
