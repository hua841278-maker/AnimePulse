import feature_flags


def test_flag_defaults_to_false(monkeypatch):
    monkeypatch.delenv("AUTO_PUBLISH_ENABLED", raising=False)
    assert feature_flags.enabled("AUTO_PUBLISH_ENABLED") is False


def test_flag_only_accepts_explicit_true_values(monkeypatch):
    monkeypatch.setenv("INDEXNOW_ENABLED", "1")
    assert feature_flags.enabled("INDEXNOW_ENABLED") is True
    monkeypatch.setenv("INDEXNOW_ENABLED", "false")
    assert feature_flags.enabled("INDEXNOW_ENABLED") is False


def test_flag_accepts_case_insensitive_true_values(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", " YES ")
    assert feature_flags.enabled("BACKLINK_PUBLISH_ENABLED") is True
