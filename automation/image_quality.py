import os

from PIL import Image


def is_usable_image(filepath: str, min_bytes: int = 1024) -> bool:
    """Reject corrupt, tiny, and near-black failure images."""
    if not filepath or not os.path.exists(filepath):
        return False

    try:
        if os.path.getsize(filepath) < min_bytes:
            return False

        with Image.open(filepath) as image:
            image.load()
            if image.width < 120 or image.height < 90:
                return False

            sample = image.convert("RGB").resize((64, 64))
            pixels = list(sample.getdata())
            total = len(pixels)
            mean = sum((r + g + b) / 3 for r, g, b in pixels) / total
            near_black_ratio = sum(1 for r, g, b in pixels if max(r, g, b) < 35) / total

        return not (mean < 28 and near_black_ratio > 0.92)
    except Exception:
        return False
