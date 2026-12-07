"""Harmless targeted SVG text render with a known font and a blank control."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


WIDTH, HEIGHT = 96, 48
WHITE = bytes((255, 255, 255, 255))
GLYPH = "<text x='8' y='36' font-size='34' font-family='DejaVu Sans' fill='red'>Aa</text>"


def svg_text_smoke(ffmpeg: Path, font: Path) -> int:
    if font.name != "DejaVuSans.ttf" or not font.is_file():
        raise ValueError("SVG text requires the exact DejaVu Sans fixture file")
    with tempfile.TemporaryDirectory(prefix="base2-svg-text-") as workspace:
        root = Path(workspace)
        fonts = root / "fonts"
        fonts.mkdir()
        shutil.copyfile(font, fonts / "DejaVuSans.ttf")
        config = root / "fonts.conf"
        config.write_text(
            '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
            '<fontconfig><dir prefix="relative">fonts</dir>'
            '<cachedir prefix="relative">cache</cachedir></fontconfig>',
            encoding="utf-8",
        )

        def render(text: str) -> bytes:
            svg = root / "fixture.svg"
            svg.write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}">'
                '<rect width="100%" height="100%" fill="white"/>' + text + '</svg>',
                encoding="utf-8",
            )
            env = {"PATH": os.defpath, "LC_ALL": "C", "FONTCONFIG_FILE": str(config),
                   "FONTCONFIG_PATH": str(root), "HOME": str(root),
                   "XDG_CACHE_HOME": str(root / "cache")}
            result = subprocess.run(
                [ffmpeg, "-v", "error", "-nostdin", "-xerror", "-f", "image2",
                 "-c:v", "librsvg", "-i", svg, "-frames:v", "1", "-threads:v", "1",
                 "-pix_fmt", "bgra", "-f", "rawvideo", "-"],
                check=True, capture_output=True, env=env, timeout=20,
            )
            if len(result.stdout) != WIDTH * HEIGHT * 4:
                raise ValueError("SVG text fixture returned the wrong frame dimensions")
            return result.stdout

        blank = render("")
        if blank != WHITE * (WIDTH * HEIGHT):
            raise ValueError("Blank SVG control was not solid white")
        painted = render(GLYPH)
        red = sum(b < 55 and g < 55 and r > 235 and a == 255
                  for b, g, r, a in zip(painted[0::4], painted[1::4], painted[2::4], painted[3::4]))
        if not 120 <= red <= 1400:
            raise ValueError(f"SVG glyphs painted {red} red pixels; expected 120–1400")
        return red


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("ffmpeg", type=Path)
    parser.add_argument("font", type=Path)
    args = parser.parse_args()
    print(f"SVG text fixture painted {svg_text_smoke(args.ffmpeg.resolve(), args.font.resolve())} red pixels.")
