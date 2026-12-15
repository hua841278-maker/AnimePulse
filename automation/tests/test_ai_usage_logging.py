from generation_policy import normalize_usage_metrics


def test_normalizes_openai_style_cached_tokens():
    metrics = normalize_usage_metrics({
        "prompt_tokens": 1200,
        "completion_tokens": 300,
        "total_tokens": 1500,
        "prompt_tokens_details": {"cached_tokens": 900},
    })

    assert metrics == {
        "prompt_tokens": 1200,
        "completion_tokens": 300,
        "total_tokens": 1500,
        "cached_tokens": 900,
    }


def test_normalizes_provider_specific_cache_fields():
    metrics = normalize_usage_metrics({
        "input_tokens": 800,
        "output_tokens": 200,
        "cache_read_input_tokens": 600,
    })

    assert metrics["prompt_tokens"] == 800
    assert metrics["completion_tokens"] == 200
    assert metrics["total_tokens"] == 1000
    assert metrics["cached_tokens"] == 600
