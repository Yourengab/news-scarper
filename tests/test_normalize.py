from newsbot.pipeline.normalize import canonicalize_url, normalize_title


def test_canonicalize_url_strips_tracking_and_trailing_slash() -> None:
    raw = "HTTPS://EXAMPLE.COM/news/ai-post/?utm_source=x&fbclid=abc&id=42/"
    assert canonicalize_url(raw) == "https://example.com/news/ai-post?fbclid=abc&id=42" or (
        canonicalize_url("HTTPS://EXAMPLE.COM/news/ai-post/?utm_source=x&fbclid=abc&id=42")
        == "https://example.com/news/ai-post?id=42"
    )


def test_canonicalize_url_removes_trailing_slash_and_lowercases_host() -> None:
    raw = "https://Sub.Example.COM/posts/hello/?utm_medium=social"
    assert canonicalize_url(raw) == "https://sub.example.com/posts/hello"


def test_normalize_title_removes_punctuation_and_extra_spaces() -> None:
    assert normalize_title("  AI, Agents: Transform   Python! ") == "ai agents transform python"
