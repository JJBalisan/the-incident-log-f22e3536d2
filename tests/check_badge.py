"""Render the show's text settings on a blank image, without the private kit."""

import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "fonts/montserrat/Montserrat[wght].ttf"
SHA256 = "0f7b311b2f3279e4eef9b2f968bcdbab6e28f4daeb1f049f4f278a902bcd82f7"


def check(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Expected the Montserrat file shipped by podcast-kit")
    badge = json.loads(Path("show.json").read_bytes())["badge"]
    assert badge["style"] == "text"
    assert badge["font"] == FONT and badge["variation"] == "ExtraBold"
    assert "index" not in badge
    assert badge["max_width"] == 470 and badge["size"] == 130
    for number in (1, 37, 100, 999, 1000, 9999):
        text = badge["format"].format(no=number)
        assert text == f"EP {number}"
        image = Image.new("L", (2200, 500))
        draw = ImageDraw.Draw(image)
        # Match the kit's four-point steps and bounding-box centring.
        for size in range(badge["size"], 9, -4):
            font = ImageFont.truetype(str(path), size)
            font.set_variation_by_name(badge["variation"])
            assert font.getname() == ("Montserrat", "ExtraBold")
            lft, top, right, bottom = draw.textbbox((0, 0), text, font=font)
            if right - lft <= badge["max_width"]:
                break
        else:
            raise ValueError(f"{text} does not fit")
        x = badge["cx"] - (lft + right) / 2
        y = badge["cy"] - (top + bottom) / 2
        draw.text((x, y), text, font=font, fill=255)
        left, top, right, bottom = image.getbbox()
        assert 0 < left < right < image.width
        assert 0 < top < bottom < image.height
        assert right - left <= badge["max_width"]
        print(text, size, right - left)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
