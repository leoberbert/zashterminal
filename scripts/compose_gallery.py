#!/usr/bin/env python3
"""Turn raw captures (scripts/capture_gallery.py) into README marketing cards.

  python3 scripts/compose_gallery.py

Reads RAW_DIR (default /tmp/zash-gallery-raw) and writes docs/gallery/*.png:
each screenshot on a branded gradient with a headline and a one-line pitch.
"""

from __future__ import annotations

import glob
import os
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
RAW = Path(os.environ.get("RAW_DIR", "/tmp/zash-gallery-raw"))
OUT = ROOT / "docs" / "gallery"

W, H = 1920, 1200
SS = 2  # supersampling for rounded masks

# stem -> (headline, pitch)
COPY = {
    "01-main-terminal": (
        "Everything you do over SSH, in one window",
        "Sessions, files, monitoring, search and AI. Native GTK4, zero Electron.",
    ),
    "02-multipane": (
        "Split. Watch. Ship.",
        "Logs, metrics and a shell side by side. Save the layout and bring it back in one click.",
    ),
    "03-file-manager": (
        "Your files, right under your shell",
        "Browse local and remote (SFTP) folders. Drag, drop, edit and upload on save.",
    ),
    "04-search-all-tabs": (
        "Find it in any tab, instantly",
        "Search every open terminal at once, with regex and case matching.",
    ),
    "05-broadcast": (
        "Type once. Run everywhere.",
        "Broadcast a command to the panes, tabs or groups you pick, and see exactly who receives it.",
    ),
    "06-color-schemes": (
        "30 color schemes, live preview",
        "Pick one, or let Pywal match your wallpaper.",
    ),
    "07-preferences": (
        "Make it yours",
        "Live terminal preview, fonts, themes, transparency and background blur.",
    ),
    "08-ai-config": (
        "AI only when you ask",
        "OpenAI, Claude, Gemini, Grok, Ollama or your own endpoint. Keys stay in your keyring.",
    ),
    "09-highlight": (
        "Readable output, automatically",
        "Highlight rules for 50+ commands. Errors, warnings and IPs jump out.",
    ),
    "10-session-edit": (
        "Servers made simple",
        "Folders, SSH keys, jump hosts, tunnels, post-login commands and tab colors.",
    ),
    "11-shortcuts": (
        "Keyboard first",
        "Searchable, fully customizable shortcuts with conflict detection.",
    ),
    "12-command-manager": (
        "Your best commands, one click away",
        "Save snippets with forms and icons. Insert, run or open them as a dialog.",
    ),
    "13-sessions-sidebar": (
        "Every server, one click away",
        "Folders, favorites, live status. Imports SecureCRT, PuTTY, mRemoteNG and OpenSSH.",
    ),
    "14-command-palette": (
        "Ctrl+Shift+P and go anywhere",
        "One search box for sessions, layouts, commands, actions and preferences.",
    ),
    "15-monitor-panel": (
        "Know your host at a glance",
        "CPU, memory, disks, network and latency for local shells and SSH hosts.",
    ),
    "16-monitor-window": (
        "Deep host insight, without leaving the terminal",
        "Per-core CPU, load, all disks and the top processes in a detachable window.",
    ),
    "17-history": (
        "Pick up right where you left off",
        "Recent sessions, newest first. One click to reconnect.",
    ),
}

CROP = {"12-command-manager"}

BOLD = "/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf"
FALLBACK = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def font(size: int, weight: str) -> ImageFont.FreeTypeFont:
    try:
        f = ImageFont.truetype(BOLD, size)
        f.set_variation_by_name(weight)
        return f
    except (OSError, ValueError):
        return ImageFont.truetype(FALLBACK, size)


def background() -> Image.Image:
    """Aurora gradient (navy -> violet -> blue) with soft colored glows."""
    small = Image.new("RGB", (W // 8, H // 8))
    px = small.load()
    stops = [(0.0, (14, 16, 38)), (0.55, (38, 24, 92)), (1.0, (12, 62, 110))]
    for y in range(small.height):
        for x in range(small.width):
            t = (x / small.width * 0.6) + (y / small.height * 0.4)
            for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
                if t <= t1:
                    k = (t - t0) / (t1 - t0)
                    px[x, y] = tuple(int(a + (b - a) * k) for a, b in zip(c0, c1))
                    break
    img = small.resize((W, H), Image.BICUBIC)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    d.ellipse((-300, -400, 900, 500), fill=(124, 92, 255, 90))
    d.ellipse((1250, 700, 2300, 1500), fill=(34, 211, 238, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    return Image.alpha_composite(img.convert("RGBA"), glow)


def rounded(img: Image.Image, radius: int) -> Image.Image:
    img = img.convert("RGBA")
    mask = Image.new("L", (img.width * SS, img.height * SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), radius * SS, fill=255
    )
    img.putalpha(mask.resize(img.size, Image.LANCZOS))
    return img


def paste_with_shadow(canvas: Image.Image, shot: Image.Image, xy: tuple[int, int]) -> None:
    x, y = xy
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (x, y + 24, x + shot.width, y + shot.height + 24), 18, fill=(0, 0, 0, 170)
    )
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(34)))
    border = Image.new("RGBA", (shot.width + 2, shot.height + 2), (255, 255, 255, 46))
    canvas.alpha_composite(rounded(border, 19), (x - 1, y - 1))
    canvas.alpha_composite(shot, (x, y))


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=fnt) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def crop_to_content(img: Image.Image) -> Image.Image:
    """Trim the flat backdrop around a dialog captured inside a larger window."""
    rgb = img.convert("RGB")
    flat = Image.new("RGB", rgb.size, rgb.getpixel((2, 2)))
    box = ImageChops.difference(rgb, flat).point(lambda v: 255 if v > 6 else 0).getbbox()
    return img.crop(box) if box else img


def compose(raw: Path, headline: str, pitch: str) -> Image.Image:
    canvas = background()
    draw = ImageDraw.Draw(canvas)
    shot = Image.open(raw).convert("RGBA")
    if raw.stem in CROP:
        shot = crop_to_content(shot)
    h_font, p_font, b_font = font(66, "Bold"), font(30, "Regular"), font(24, "Bold")
    wide = shot.width / shot.height >= 1.3

    if wide:
        y = 78
        for line in wrap(draw, headline, h_font, W - 240):
            tw = draw.textlength(line, font=h_font)
            draw.text(((W - tw) / 2, y), line, font=h_font, fill=(255, 255, 255))
            y += 78
        for line in wrap(draw, pitch, p_font, 1500):
            tw = draw.textlength(line, font=p_font)
            draw.text(((W - tw) / 2, y + 6), line, font=p_font, fill=(196, 204, 255))
            y += 40
        top = y + 46
        box_w, box_h = 1780, H - top - 56
        scale = min(box_w / shot.width, box_h / shot.height)
        shot = shot.resize((round(shot.width * scale), round(shot.height * scale)), Image.LANCZOS)
        sx = (W - shot.width) // 2
        sy = top + (box_h - shot.height) // 2
        paste_with_shadow(canvas, rounded(shot, 18), (sx, sy))
    else:
        box_w, box_h = 940, 1000
        scale = min(box_w / shot.width, box_h / shot.height, 1.6)
        shot = shot.resize((round(shot.width * scale), round(shot.height * scale)), Image.LANCZOS)
        sx = W - 120 - box_w // 2 - shot.width // 2
        sy = (H - shot.height) // 2
        paste_with_shadow(canvas, rounded(shot, 18), (sx, sy))
        tx, tw_max = 130, 720
        lines = wrap(draw, headline, h_font, tw_max)
        plines = wrap(draw, pitch, p_font, tw_max)
        block = len(lines) * 78 + 24 + len(plines) * 42
        y = (H - block) // 2
        for line in lines:
            draw.text((tx, y), line, font=h_font, fill=(255, 255, 255))
            y += 78
        y += 24
        for line in plines:
            draw.text((tx, y), line, font=p_font, fill=(196, 204, 255))
            y += 42

    mark = "Zashterminal"
    mw = draw.textlength(mark, font=b_font)
    draw.text((W - mw - 48, H - 56), mark, font=b_font, fill=(255, 255, 255, 150))
    return canvas.convert("RGB")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()
    for path in sorted(glob.glob(str(RAW / "*.png"))):
        raw = Path(path)
        headline, pitch = COPY[raw.stem]
        card = compose(raw, headline, pitch)
        dest = OUT / raw.name
        card.save(dest, optimize=True)
        print(f"wrote {dest.relative_to(ROOT)} ({dest.stat().st_size // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
