"""Small, conservative image checks for claims made by the visual model."""
from __future__ import annotations

from pathlib import Path


def broad_band_over_field(image_path: Path, bbox: tuple[float, float, float, float]) -> bool:
    """Find an opaque horizontal band that reaches the upper edge of a text field.

    A thin printed label border is ignored. The check only identifies a visible
    obstruction; it does not infer how many labels exist or where hidden lines go.
    """
    from PIL import Image

    try:
        with Image.open(image_path) as source:
            image = source.convert("RGB")
    except OSError:
        # Non-image materials are handled by the main perception path.
        return False
    width, height = image.size
    x1 = max(0, int(bbox[0] * width))
    x2 = min(width, int(bbox[2] * width))
    top = int(bbox[1] * height)
    bottom = int(bbox[3] * height)
    if x2 - x1 < 20 or bottom <= top:
        return False

    # The interior below the text provides the local background color. If that
    # point is unavailable, avoid making a visual claim.
    baseline_y = bottom + max(5, int(0.01 * height))
    if baseline_y >= height:
        return False
    background = image.getpixel(((x1 + x2) // 2, baseline_y))
    start = max(0, top - int(0.03 * height))
    stop = min(height, top + int(0.015 * height))
    step = max(1, (x2 - x1) // 60)
    xs = range(x1, x2, step)
    run_start = None
    for y in range(start, stop + 1):
        samples = [image.getpixel((x, y)) for x in xs]
        # Quantization tolerates mild JPEG compression without treating text as
        # a solid strip. Compare the dominant color to the nearby background.
        buckets: dict[tuple[int, int, int], int] = {}
        for rgb in samples:
            bucket = tuple(channel // 16 for channel in rgb)
            buckets[bucket] = buckets.get(bucket, 0) + 1
        dominant, count = max(buckets.items(), key=lambda item: item[1])
        color = tuple(channel * 16 + 8 for channel in dominant)
        distance = max(abs(a - b) for a, b in zip(color, background))
        solid = count / len(samples) >= 0.9 and distance >= 35
        if solid and run_start is None:
            run_start = y
        if (not solid or y == stop) and run_start is not None:
            run_end = y if solid else y - 1
            if (run_end - run_start + 1 >= max(8, int(0.008 * height))
                    and run_end >= top - int(0.005 * height)):
                return True
            run_start = None
    return False
