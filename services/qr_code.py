from pathlib import Path

from PIL import Image, ImageDraw
import qrcode

from services.image_processor import get_font, wrap_text
from services.media import MediaError


def build_fairytale_qr_payload(
    title: str,
    tale_id: str | None = None,
    bot_username: str | None = None,
    fallback_text: str | None = None,
) -> str:
    """QR-kod ichiga yoziladigan havola yoki matnni tayyorlaydi."""
    clean_username = (bot_username or "").strip().lstrip("@")
    if clean_username and tale_id:
        return f"https://t.me/{clean_username}?start=ertak_{tale_id}"

    snippet = " ".join((fallback_text or "").split())[:420]
    if snippet:
        return f"{title}\n\n{snippet}"
    return title or "Aqlvoy ovozli ertak"


def generate_fairytale_qr_image(
    payload: str,
    output_path: Path,
    title: str = "Ovozli ertak",
    subtitle: str | None = None,
) -> Path:
    """Ertak uchun sarlavhali va bezatilgan QR-kod PNG tasvirini yaratadi."""
    cleaned_payload = (payload or "").strip()
    if not cleaned_payload:
        raise MediaError("QR-kod uchun ma'lumot bo'sh bo'lmasligi kerak.")

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=3,
    )
    qr.add_data(cleaned_payload)
    qr.make(fit=True)

    qr_img = qr.make_image(fill_color="#18224B", back_color="#FFFFFF").convert("RGB")
    qr_size = 480
    qr_img = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)

    card_w = 620
    header_h = 128
    footer_h = 92
    card_h = header_h + qr_size + footer_h

    card = Image.new("RGB", (card_w, card_h), (255, 255, 255))
    draw = ImageDraw.Draw(card)

    # Yuqori sarlavha paneli
    draw.rectangle((0, 0, card_w, header_h), fill=(26, 38, 84))

    title_font = get_font(28, bold=True)
    badge_font = get_font(17, bold=False)
    footer_font = get_font(18, bold=True)

    draw.text((34, 20), "AQLVOY OVOZLI ERTAK", font=badge_font, fill=(182, 204, 255))

    wrapped_title = wrap_text(draw, title or "Ertak", title_font, card_w - 68)[:2]
    y = 50
    for line in wrapped_title:
        draw.text((34, y), line, font=title_font, fill=(255, 255, 255))
        y += 34

    # QR kodni markazga joylaymiz
    qr_x = (card_w - qr_size) // 2
    qr_y = header_h + 16
    draw.rounded_rectangle(
        (qr_x - 10, qr_y - 10, qr_x + qr_size + 10, qr_y + qr_size + 10),
        radius=18,
        outline=(215, 222, 240),
        width=3,
    )
    card.paste(qr_img, (qr_x, qr_y))

    # Pastki izoh
    footer_text = subtitle or "QR-kodni skanerlang va ertakni tinglang"
    bbox = draw.textbbox((0, 0), footer_text, font=footer_font)
    fw = bbox[2] - bbox[0]
    fx = max(20, (card_w - fw) // 2)
    fy = header_h + qr_size + 34
    draw.text((fx, fy), footer_text, font=footer_font, fill=(44, 56, 102))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    card.save(output_path, format="PNG")
    return output_path
