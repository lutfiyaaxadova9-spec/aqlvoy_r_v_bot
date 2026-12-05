from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from services.media import MediaError

RATIO_SIZES: dict[str, tuple[int, int]] = {
    "ratio_9_16": (1080, 1920),
    "ratio_1_1": (1080, 1080),
    "ratio_16_9": (1920, 1080),
}

IMAGE_ACTION_LABELS: dict[str, str] = {
    "bw": "⚫ Qora-oq",
    "sepia": "🟤 Sepia",
    "vintage": "🎞 Vintage",
    "blur": "💧 Xiralashtirish",
    "sharpen": "✨ Tiniqlashtirish",
    "bright": "☀️ Yorqin",
    "mirror": "🪞 Ko'zgu",
    "rotate": "🔄 90°",
    "frame": "🖼 Ramka",
    "ratio_9_16": "📱 9:16",
    "ratio_1_1": "🟦 1:1",
    "ratio_16_9": "📺 16:9",
    "caption": "✍️ Matn qo'shish",
}

STORY_PALETTES: tuple[tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]], ...] = (
    ((18, 28, 64), (58, 96, 158), (130, 180, 240)),
    ((58, 22, 54), (146, 56, 98), (242, 162, 132)),
    ((15, 52, 56), (34, 118, 106), (142, 218, 190)),
    ((46, 30, 74), (108, 66, 152), (206, 164, 245)),
    ((54, 34, 22), (148, 86, 44), (242, 196, 128)),
    ((22, 36, 48), (62, 92, 118), (176, 206, 226)),
)

FONT_CANDIDATES_REGULAR = (
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)

FONT_CANDIDATES_BOLD = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\calibrib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


def get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Tizimdagi Unicode TTF shriftni topadi, aks holda standart shriftni qaytaradi."""
    candidates = FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    """Matnni berilgan piksel kenglikka moslab satrlarga bo'ladi."""
    lines: list[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        words = paragraph.split()
        if not words:
            if lines:
                lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            bbox = draw.textbbox((0, 0), candidate, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


def _load_rgb_image(input_path: Path) -> Image.Image:
    """Rasmni xavfsiz ochadi, EXIF yo'nalishini to'g'rilaydi va RGB ga o'tkazadi."""
    if not input_path.exists():
        raise MediaError("Kiruvchi rasm fayli topilmadi.")
    try:
        with Image.open(input_path) as raw:
            transposed = ImageOps.exif_transpose(raw)
            if transposed.mode in ("RGBA", "LA") or (
                transposed.mode == "P" and "transparency" in transposed.info
            ):
                rgba = transposed.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (18, 18, 24))
                bg.paste(rgba, mask=rgba.split()[3])
                return bg
            return transposed.convert("RGB")
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError("Rasm faylini o'qib bo'lmadi. Yaroqli rasm yuboring.") from exc


def fit_image_with_backdrop(img: Image.Image, target_size: tuple[int, int]) -> Image.Image:
    """Rasmni xiralashtirilgan fon bilan kerakli o'lchamga chiroyli moslashtiradi."""
    target_w, target_h = target_size
    backdrop = ImageOps.fit(img, (target_w, target_h), method=Image.Resampling.LANCZOS)
    backdrop = backdrop.filter(ImageFilter.GaussianBlur(radius=28))
    backdrop = ImageEnhance.Brightness(backdrop).enhance(0.58)

    fg = ImageOps.contain(img, (target_w, target_h), method=Image.Resampling.LANCZOS)
    offset_x = (target_w - fg.width) // 2
    offset_y = (target_h - fg.height) // 2
    backdrop.paste(fg, (offset_x, offset_y))
    return backdrop


def _apply_sepia(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img)
    sepia = ImageOps.colorize(gray, black="#24160b", mid="#9e744c", white="#f5e6cc")
    return sepia.convert("RGB")


def _apply_vignette(img: Image.Image, strength: float = 0.45) -> Image.Image:
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    inset_x = int(w * 0.08)
    inset_y = int(h * 0.08)
    draw.ellipse((inset_x, inset_y, w - inset_x, h - inset_y), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=max(12, min(w, h) // 8)))
    dark = ImageEnhance.Brightness(img).enhance(max(0.2, 1.0 - strength))
    return Image.composite(img, dark, mask)


def _apply_frame(img: Image.Image) -> Image.Image:
    border_outer = max(14, min(img.size) // 36)
    border_inner = max(4, border_outer // 3)
    framed = ImageOps.expand(img, border=border_inner, fill=(214, 178, 102))
    framed = ImageOps.expand(framed, border=border_outer, fill=(24, 26, 34))
    return framed


def _draw_caption_overlay(
    img: Image.Image,
    text: str,
    position: str = "bottom",
) -> Image.Image:
    """Rasmga o'qishga qulay shaffof fonli matn qatlamini chizadi."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        raise MediaError("Matn bo'sh bo'lmasligi kerak.")

    base = img.convert("RGBA")
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = max(22, min(58, int(min(w, h) * 0.048)))
    font = get_font(font_size, bold=True)
    max_text_width = int(w * 0.84)
    lines = wrap_text(draw, cleaned, font, max_text_width)

    line_heights: list[int] = []
    line_widths: list[int] = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line or "A", font=font)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])

    line_gap = max(8, font_size // 4)
    total_text_h = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    pad_x = max(24, int(w * 0.04))
    pad_y = max(18, int(h * 0.022))
    box_w = min(int(w * 0.92), max(line_widths, default=100) + pad_x * 2)
    box_h = total_text_h + pad_y * 2

    box_x1 = (w - box_w) // 2
    if position == "lower_third":
        box_y2 = h - max(48, int(h * 0.11))
    else:
        box_y2 = h - max(28, int(h * 0.05))
    box_y1 = max(20, box_y2 - box_h)
    box_x2 = box_x1 + box_w

    radius = max(16, min(box_w, box_h) // 10)
    draw.rounded_rectangle(
        (box_x1, box_y1, box_x2, box_y2),
        radius=radius,
        fill=(10, 12, 18, 188),
        outline=(255, 255, 255, 48),
        width=2,
    )

    y = box_y1 + pad_y
    for idx, line in enumerate(lines):
        lw = line_widths[idx]
        lh = line_heights[idx]
        x = (w - lw) // 2
        draw.text((x + 2, y + 2), line, font=font, fill=(0, 0, 0, 180))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += lh + line_gap

    return Image.alpha_composite(base, overlay).convert("RGB")


def apply_image_effect(
    input_path: Path,
    output_path: Path,
    action: str,
    text: str | None = None,
) -> Path:
    """Rasmga tanlangan effekt, o'lcham yoki matnni qo'llaydi."""
    img = _load_rgb_image(input_path)

    if action == "bw":
        result = ImageEnhance.Contrast(ImageOps.grayscale(img).convert("RGB")).enhance(1.15)
    elif action == "sepia":
        result = _apply_sepia(img)
    elif action == "vintage":
        muted = ImageEnhance.Color(img).enhance(0.68)
        warm = ImageEnhance.Contrast(muted).enhance(1.08)
        tint = Image.new("RGB", warm.size, (245, 210, 165))
        blended = Image.blend(warm, tint, alpha=0.14)
        result = _apply_vignette(blended, strength=0.45)
    elif action == "blur":
        radius = max(4, min(img.size) // 120)
        result = img.filter(ImageFilter.GaussianBlur(radius=radius))
    elif action == "sharpen":
        result = img.filter(ImageFilter.UnsharpMask(radius=2, percent=170, threshold=3))
    elif action == "bright":
        result = ImageEnhance.Brightness(img).enhance(1.15)
        result = ImageEnhance.Contrast(result).enhance(1.12)
        result = ImageEnhance.Color(result).enhance(1.15)
    elif action == "mirror":
        result = ImageOps.mirror(img)
    elif action == "rotate":
        result = img.rotate(-90, expand=True)
    elif action == "frame":
        result = _apply_frame(img)
    elif action in RATIO_SIZES:
        result = fit_image_with_backdrop(img, RATIO_SIZES[action])
    elif action == "caption":
        result = _draw_caption_overlay(img, text or "", position="bottom")
    else:
        raise MediaError(f"Noma'lum rasm amali: {action}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {"quality": 92} if output_path.suffix.lower() in (".jpg", ".jpeg") else {}
    result.save(output_path, **save_kwargs)
    return output_path


def create_story_card(size: tuple[int, int], scene_index: int) -> Image.Image:
    """Hikoya sahnasi uchun badiiy gradient fon tasvirini yaratadi."""
    w, h = size
    top_rgb, bottom_rgb, accent_rgb = STORY_PALETTES[scene_index % len(STORY_PALETTES)]

    strip = Image.new("RGB", (1, h))
    strip_pixels: list[tuple[int, int, int]] = []
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * t)
        strip_pixels.append((r, g, b))
    strip.putdata(strip_pixels)
    bg = strip.resize((w, h), Image.Resampling.BILINEAR).convert("RGBA")

    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    r1 = int(min(w, h) * 0.42)
    cx1 = int(w * (0.25 if scene_index % 2 == 0 else 0.75))
    cy1 = int(h * 0.28)
    draw.ellipse((cx1 - r1, cy1 - r1, cx1 + r1, cy1 + r1), fill=(*accent_rgb, 68))

    r2 = int(min(w, h) * 0.34)
    cx2 = int(w * (0.78 if scene_index % 2 == 0 else 0.22))
    cy2 = int(h * 0.56)
    draw.ellipse((cx2 - r2, cy2 - r2, cx2 + r2, cy2 + r2), fill=(255, 255, 255, 28))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(32, min(w, h) // 12)))
    combined = Image.alpha_composite(bg, glow).convert("RGB")
    return _apply_vignette(combined, strength=0.32)


def render_story_slide(
    output_path: Path,
    text: str,
    target_size: tuple[int, int],
    scene_index: int,
    total_scenes: int,
    source_image_path: Path | None = None,
) -> Path:
    """Hikoya sahnasi uchun rasm + subtitr slaydini PNG sifatida chizadi."""
    if source_image_path is not None:
        raw_img = _load_rgb_image(source_image_path)
        canvas = fit_image_with_backdrop(raw_img, target_size)
    else:
        canvas = create_story_card(target_size, scene_index)

    # Sahna raqami nishonini yuqori o'ng burchakka chizamiz
    base = canvas.convert("RGBA")
    w, h = base.size
    badge_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge_layer)
    badge_text = f"{scene_index + 1} / {max(1, total_scenes)}"
    badge_font = get_font(max(20, min(32, int(min(w, h) * 0.026))), bold=True)
    bbox = draw.textbbox((0, 0), badge_text, font=badge_font)
    bw = (bbox[2] - bbox[0]) + 34
    bh = (bbox[3] - bbox[1]) + 20
    margin = max(24, int(min(w, h) * 0.032))
    bx2 = w - margin
    bx1 = bx2 - bw
    by1 = margin
    by2 = by1 + bh
    draw.rounded_rectangle(
        (bx1, by1, bx2, by2),
        radius=bh // 2,
        fill=(10, 12, 18, 165),
        outline=(255, 255, 255, 60),
        width=2,
    )
    draw.text((bx1 + 17, by1 + 8), badge_text, font=badge_font, fill=(255, 255, 255, 235))
    composed = Image.alpha_composite(base, badge_layer).convert("RGB")

    cleaned = " ".join((text or "").split())
    if cleaned:
        composed = _draw_caption_overlay(composed, cleaned, position="lower_third")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(output_path, format="PNG")
    return output_path
