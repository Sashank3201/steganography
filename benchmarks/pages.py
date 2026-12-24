"""Pages of text, because confidential images are often documents."""

import numpy as np
from PIL import Image, ImageDraw, ImageFont

_WORDS = (  # noqa: SIM905 - easier to read than a list
    "the board approved a new budget for regional sales while legal reviews every contract before "
    "launch margin fell due to supplier costs and currency effects our plan assumes stable demand "
    "in autumn customers asked about delivery times pricing quality support risk data access roles "
    "audit security team report draft final version market share growth forecast staff training"
).split()


def page(seed: int) -> Image.Image:
    """Return a report with a heading, paragraphs and a table. Every seed gives other text."""
    random = np.random.default_rng(seed)
    image = Image.new("RGB", (900, 1200), "white")
    draw = ImageDraw.Draw(image)
    text, heading = ImageFont.load_default(16), ImageFont.load_default(32)
    draw.text((70, 60), "Quarterly report, confidential", fill="black", font=heading)
    y = 130
    while y < 870:
        line = " ".join(random.choice(_WORDS, 12)).capitalize()
        draw.text((70, y), line[:90], fill=(20, 20, 20), font=text)
        y += 24 if random.random() < 0.85 else 44
    for row in range(5):
        for column in range(4):
            left, top = 70 + column * 180, 920 + row * 34
            draw.rectangle((left, top, left + 180, top + 34), outline=(120, 120, 120))
            number = f"{random.integers(100, 99_999):,}"
            entry = number if row and column else str(random.choice(_WORDS))
            draw.text((left + 10, top + 8), entry, fill="black", font=text)
    return image
