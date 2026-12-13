import logging
from pathlib import Path
import random
import shutil
from typing import Any, Callable
from urllib.parse import quote

from gradio_client import Client, handle_file
import httpx

from services.media import MediaError
from services.story_ai import generate_scene_image_with_gemini

logger = logging.getLogger(__name__)

HF_IMAGE_SPACE = "black-forest-labs/FLUX.1-schnell"

# Formatga mos (kenglik, balandlik) o'lchamlar (FLUX.1-schnell uchun 64 ga karrali)
FLUX_DIMENSIONS: dict[str, tuple[int, int]] = {
    "9:16": (576, 1024),
    "16:9": (1024, 576),
    "1:1": (768, 768),
}

# LTX-Video uchun 32 ga karrali o'lchamlar (256..1280 oralig'ida)
LTX_DIMENSIONS: dict[str, tuple[int, int]] = {
    "9:16": (512, 768),
    "16:9": (768, 512),
    "1:1": (512, 512),
}

DEFAULT_NEGATIVE_PROMPT = (
    "two heads, duplicate head, merged bodies, Siamese, extra limbs, deformed anatomy, "
    "black screen, static image, frozen frame, text, subtitles, captions, watermark, logo, "
    "blurry, distorted face, deformed hands, low quality, jittery"
)


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    markers = (
        "quota",
        "zerogpu",
        "gpu duration",
        "exceeded",
        "rate limit",
        "too many requests",
        "429",
        "sign in",
        "pro user",
    )
    return any(marker in msg for marker in markers)


def _make_gradio_client(
    space_id: str,
    hf_token: str | None = None,
    proxy_url: str | None = None,
    download_dir: Path | None = None,
) -> Client:
    kwargs: dict[str, Any] = {
        "verbose": False,
    }
    if hf_token:
        kwargs["token"] = hf_token
    if download_dir is not None:
        download_dir.mkdir(parents=True, exist_ok=True)
        kwargs["download_files"] = str(download_dir)
    if proxy_url and proxy_url.lower().startswith(("http://", "https://", "socks")):
        kwargs["httpx_kwargs"] = {"proxy": proxy_url, "timeout": 180.0}
    else:
        kwargs["httpx_kwargs"] = {"timeout": 180.0}
    return Client(space_id, **kwargs)


def _extract_file_path(payload: Any) -> Path | None:
    """Gradio qaytargan dict/tuple/str natijasidan mahalliy fayl yo'lini ajratib oladi."""
    if payload is None:
        return None
    if isinstance(payload, (list, tuple)):
        for item in payload:
            found = _extract_file_path(item)
            if found is not None:
                return found
        return None
    if isinstance(payload, dict):
        if "video" in payload:
            found = _extract_file_path(payload["video"])
            if found is not None:
                return found
        raw_path = payload.get("path")
        if raw_path:
            candidate = Path(str(raw_path))
            if candidate.exists() and candidate.stat().st_size > 0:
                return candidate
        return None
    if isinstance(payload, (str, Path)):
        candidate = Path(str(payload))
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    return None


def _copy_result_file(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() != dst.resolve():
        shutil.copy2(src, dst)
    return dst


def _generate_image_with_pollinations(
    image_prompt: str,
    output_path: Path,
    width: int,
    height: int,
    proxy_url: str | None = None,
) -> Path | None:
    """Zaxira bepul va limitsiz FLUX rasm generatori (Pollinations AI)."""
    seed = random.randint(1, 999_999)
    encoded_prompt = quote(image_prompt.strip())
    encoded_negative = quote(DEFAULT_NEGATIVE_PROMPT)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded_prompt}"
        f"?width={width}&height={height}&seed={seed}&model=flux&nologo=true"
        f"&negative={encoded_negative}"
    )
    client_kwargs: dict[str, Any] = {"timeout": 90.0, "follow_redirects": True}
    if proxy_url and proxy_url.lower().startswith(("http://", "https://", "socks")):
        client_kwargs["proxy"] = proxy_url

    try:
        with httpx.Client(**client_kwargs) as client:
            resp = client.get(url)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "").lower()
            if resp.content and len(resp.content) > 5_000 and "image" in content_type:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(resp.content)
                return output_path
    except Exception as exc:
        logger.warning("Pollinations AI zaxira rasm yaratishda xato: %s", exc)
    return None


def generate_cartoon_scene_image(
    image_prompt: str,
    output_path: Path,
    format_key: str = "9:16",
    hf_token: str | None = None,
    gemini_api_key: str | None = None,
    proxy_url: str | None = None,
) -> Path:
    """Sahna uchun 3D multfilm rasmini yaratadi (HF FLUX -> Pollinations FLUX -> Gemini)."""
    width, height = FLUX_DIMENSIONS.get(format_key, (576, 1024))
    quota_hit = False
    last_error: Exception | None = None

    # 1-urinish: Hugging Face ZeroGPU (FLUX.1-schnell)
    try:
        client = _make_gradio_client(
            HF_IMAGE_SPACE,
            hf_token=hf_token,
            proxy_url=proxy_url,
            download_dir=output_path.parent / "hf_dl",
        )
        result = client.predict(
            prompt=image_prompt,
            seed=0,
            randomize_seed=True,
            width=width,
            height=height,
            num_inference_steps=4,
            api_name="/infer",
        )
        img_path = _extract_file_path(result)
        if img_path is not None:
            return _copy_result_file(img_path, output_path)
    except Exception as exc:
        last_error = exc
        quota_hit = _is_quota_error(exc)
        logger.warning("HF FLUX rasm yaratishda xato, zaxiraga o'tilmoqda: %s", exc)

    # 2-urinish: Zaxira bepul Pollinations AI (FLUX modeli, tokensiz va limitsiz)
    pollinations_img = _generate_image_with_pollinations(
        image_prompt=image_prompt,
        output_path=output_path,
        width=width,
        height=height,
        proxy_url=proxy_url,
    )
    if pollinations_img is not None and pollinations_img.exists() and pollinations_img.stat().st_size > 0:
        logger.info("Sahna rasmi zaxira Pollinations FLUX orqali muvaffaqiyatli yaratildi.")
        return pollinations_img

    # 3-urinish: Zaxira Gemini API rasm kvotasi
    if gemini_api_key:
        gemini_img = generate_scene_image_with_gemini(
            image_prompt=image_prompt,
            output_path=output_path,
            api_key=gemini_api_key,
            proxy_url=proxy_url,
        )
        if gemini_img is not None and gemini_img.exists() and gemini_img.stat().st_size > 0:
            return gemini_img

    if quota_hit:
        hint = (
            " .env fayliga bepul HF_TOKEN qo'shing yoki birozdan so'ng qayta urinib ko'ring."
            if not hf_token
            else " Bepul kunlik ZeroGPU limiti 24 soatda yangilanadi."
        )
        raise MediaError(f"Hugging Face bepul GPU limiti tugadi (rasm yaratish).{hint}")

    raise MediaError(
        f"3D sahna rasmini yaratib bo'lmadi: {last_error or 'noma’lum xato'}"
    )


def _call_wan_lightning(
    client: Client,
    image_path: Path,
    motion_prompt: str,
    format_key: str,
    duration: float,
) -> Any:
    dur = round(max(1.5, min(8.0, duration)), 1)
    return client.predict(
        input_image=handle_file(str(image_path)),
        last_image=None,
        prompt=motion_prompt,
        steps=4,
        negative_prompt=DEFAULT_NEGATIVE_PROMPT,
        duration_seconds=dur,
        guidance_scale=1,
        guidance_scale_2=1,
        seed=42,
        randomize_seed=True,
        quality=5,
        scheduler="UniPCMultistep",
        flow_shift=3.0,
        frame_multiplier=16,
        safe_mode=False,
        video_component=True,
        api_name="/generate_video",
    )


def _call_ltx_distilled(
    client: Client,
    image_path: Path,
    motion_prompt: str,
    format_key: str,
    duration: float,
    slow_motion_flag: bool = False,
) -> Any:
    w, h = LTX_DIMENSIONS.get(format_key, (512, 768))
    dur = round(max(1.5, min(6.0, duration)), 1)
    kwargs: dict[str, Any] = {
        "prompt": motion_prompt,
        "negative_prompt": DEFAULT_NEGATIVE_PROMPT,
        "input_image_filepath": handle_file(str(image_path)),
        "input_video_filepath": None,
        "height_ui": h,
        "width_ui": w,
        "mode": "image-to-video",
        "duration_ui": dur,
        "ui_frames_to_use": 9,
        "seed_ui": 42,
        "randomize_seed": True,
        "ui_guidance_scale": 3.0,
        "improve_texture_flag": True,
        "api_name": "/image_to_video",
    }
    if slow_motion_flag:
        kwargs["slow_motion_flag"] = False
    return client.predict(**kwargs)


def _call_wan_upsampler(
    client: Client,
    image_path: Path,
    motion_prompt: str,
    format_key: str,
    duration: float,
) -> Any:
    dur = round(max(1.5, min(5.0, duration)), 1)
    return client.predict(
        input_image=handle_file(str(image_path)),
        prompt=motion_prompt,
        steps=6,
        negative_prompt=DEFAULT_NEGATIVE_PROMPT,
        duration_seconds=dur,
        guidance_scale=1,
        guidance_scale_2=1,
        seed=42,
        randomize_seed=True,
        end_image=None,
        api_name="/generate_video",
    )


VIDEO_SPACE_ADAPTERS: tuple[
    tuple[str, Callable[[Client, Path, str, str, float], Any]], ...
] = (
    ("Saravutw/WAN2.2_I2V_LIGHTNING_4-8step_custom", _call_wan_lightning),
    ("Lightricks/ltx-video-distilled", _call_ltx_distilled),
    ("Upsampler/wan-2-2-14b-image-to-video", _call_wan_upsampler),
    (
        "DeepRat/LTX-Video-ZeroGPU-Optimized",
        lambda c, img, mot, fmt, dur: _call_ltx_distilled(
            c, img, mot, fmt, dur, slow_motion_flag=True
        ),
    ),
)


def animate_scene_to_video(
    image_path: Path,
    motion_prompt: str,
    output_path: Path,
    format_key: str = "9:16",
    duration: float = 4.0,
    hf_token: str | None = None,
    proxy_url: str | None = None,
) -> Path:
    """Sahna rasmini Hugging Face ZeroGPU Image-to-Video orqali harakatli 3D videoga aylantiradi."""
    if not image_path.exists():
        raise MediaError("Jonlantirish uchun sahna rasmi topilmadi.")

    quota_errors = 0
    last_error: Exception | None = None

    for space_id, adapter in VIDEO_SPACE_ADAPTERS:
        try:
            client = _make_gradio_client(
                space_id,
                hf_token=hf_token,
                proxy_url=proxy_url,
                download_dir=output_path.parent / "hf_video_dl",
            )
            result = adapter(client, image_path, motion_prompt, format_key, duration)
            video_path = _extract_file_path(result)
            if video_path is not None:
                return _copy_result_file(video_path, output_path)
            logger.warning("%s video fayli qaytarmadi.", space_id)
        except Exception as exc:
            last_error = exc
            if _is_quota_error(exc):
                quota_errors += 1
            logger.warning("HF video generatsiya xatosi (%s): %s", space_id, exc)

    if quota_errors > 0:
        hint = (
            " .env fayliga bepul HF_TOKEN qo'shing."
            if not hf_token
            else " ZeroGPU kunlik bepul limiti tugagan bo'lishi mumkin (24 soatda yangilanadi)."
        )
        raise MediaError(
            f"Bepul 3D video yaratish GPU limiti tugadi yoki navbat band.{hint}"
        )

    raise MediaError(
        "Sahna rasmini harakatli videoga aylantirib bo'lmadi. "
        f"Xizmat javobi: {last_error or 'noma’lum xato'}"
    )