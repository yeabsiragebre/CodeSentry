from app.v8.configuration import is_production_https_origin, normalize_public_origin


def test_public_origin_removes_trailing_slash() -> None:
    assert normalize_public_origin(" https://codesentry.example/ ", "") == (
        "https://codesentry.example"
    )


def test_public_origin_uses_default_when_blank() -> None:
    assert normalize_public_origin("  ", "http://127.0.0.1:8766") == "http://127.0.0.1:8766"


def test_production_origin_accepts_https_origin() -> None:
    assert is_production_https_origin("https://codesentry.example")


def test_production_origin_rejects_path_and_query() -> None:
    assert not is_production_https_origin("https://codesentry.example/owner")
    assert not is_production_https_origin("https://codesentry.example?next=/owner")


def test_production_origin_rejects_http_and_userinfo() -> None:
    assert not is_production_https_origin("http://codesentry.example")
    assert not is_production_https_origin("https://user@codesentry.example")


def test_production_origin_rejects_invalid_port() -> None:
    assert not is_production_https_origin("https://codesentry.example:99999")
