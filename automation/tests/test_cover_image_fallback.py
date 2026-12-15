from generation_policy import select_final_cover_image


def test_uses_generated_cover_when_available():
    assert (
        select_final_cover_image(
            generated_cover="/uploads/generated.png",
            local_raw_cover="/uploads/source.jpg",
            raw_cover="https://example.com/source.jpg",
        )
        == "/uploads/generated.png"
    )


def test_falls_back_to_local_raw_cover_when_generation_fails():
    assert (
        select_final_cover_image(
            generated_cover="",
            local_raw_cover="/uploads/source.jpg",
            raw_cover="https://example.com/source.jpg",
        )
        == "/uploads/source.jpg"
    )
