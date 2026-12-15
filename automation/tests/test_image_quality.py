from pathlib import Path

from PIL import Image

from image_quality import is_usable_image


def test_rejects_nearly_black_failure_image(tmp_path: Path):
    image_path = tmp_path / "black.webp"
    Image.new("RGB", (900, 800), (16, 16, 16)).save(image_path)

    assert is_usable_image(str(image_path)) is False


def test_accepts_normal_color_image(tmp_path: Path):
    image_path = tmp_path / "normal.jpg"
    image = Image.new("RGB", (900, 800), (220, 80, 60))
    image.save(image_path, quality=92)

    assert is_usable_image(str(image_path)) is True
