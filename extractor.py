"""Read menu / home-cook profile images and return structured data.

Uses Google Gemini when an API key is given (fast, runs in the cloud), otherwise a local Ollama vision model.
"""

import io
import os
import re
from typing import Optional

import ollama
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, ValidationError

MODEL = os.environ.get("OLLAMA_MODEL", "qwen3-vl:2b-instruct")
# Tried in order: free-tier models are sometimes overloaded (503) or out of quota (429), so fall back to the next.
GEMINI_MODELS = os.environ.get("GEMINI_MODELS", "gemini-2.5-flash,gemini-flash-latest,gemini-flash-lite-latest").split(",")

# Big enough for small menu text; the model doesn't benefit from more.
MAX_IMAGE_EDGE = 1280


# ---- What the model writes. Kept as short as possible: on CPU every output token costs time. ----
# Every field is required (null/empty allowed) because small models silently skip optional ones.

class _Dish(BaseModel):
    name: str = Field(description="Dish name exactly as written")
    portion: Optional[str] = Field(description="Size/quantity if stated, e.g. 'Half', '250 g', '6 pcs'")
    price: Optional[str] = Field(description="Price exactly as written, e.g. 'Rs 120', '₹80 / 140'")


class _Section(BaseModel):
    category: Optional[str] = Field(description="Menu heading, e.g. 'Starters', 'Thali', 'Sweets'")
    dishes: list[_Dish]


class Detail(BaseModel):
    label: str = Field(description="What this is, e.g. 'Timings', 'Delivery', 'Minimum order', 'Payment'")
    value: str


class _ModelOutput(BaseModel):
    business_name: Optional[str] = Field(description="Kitchen / brand name, usually the biggest heading")
    cook_name: Optional[str] = Field(description="Name of the cook or owner, if shown")
    phone_numbers: list[str] = Field(description="All phone / WhatsApp numbers, digits as written")
    emails: list[str]
    address: Optional[str]
    social_handles: list[str] = Field(description="Instagram, Facebook, website, etc.")
    other_details: list[Detail] = Field(description="Timings, delivery, cuisine, payment modes, offers, etc.")
    sections: list[_Section]


# ---- What the rest of the app uses. ----

class MenuItem(BaseModel):
    category: Optional[str] = None
    name: str
    portion: Optional[str] = None
    price: Optional[float] = None
    price_text: Optional[str] = None


class Extraction(BaseModel):
    business_name: Optional[str] = None
    cook_name: Optional[str] = None
    phone_numbers: list[str] = []
    emails: list[str] = []
    address: Optional[str] = None
    social_handles: list[str] = []
    other_details: list[Detail] = []
    menu_items: list[MenuItem] = []


PROMPT = """These image(s) come from a home cook: a menu card, a profile/poster, or both.
Extract the information into the schema.

Rules:
- Copy names, numbers and prices exactly as written. Do not invent anything that is not visible.
- Group dishes under the menu heading they appear under. List each dish once.
- Text may be in English, Hindi, or another Indian language; keep it in its original script.
- If several images are given, treat them as pages of the same document.
- Fill business_name, phone_numbers, social_handles and other_details whenever they are present."""


class ExtractionError(Exception):
    pass


def _prepare_image(data: bytes) -> bytes:
    """Fix phone-camera rotation, shrink, and re-encode as JPEG."""
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
    except Exception as e:
        raise ExtractionError(f"Could not open image: {e}") from e
    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _blank(value: Optional[str]) -> Optional[str]:
    return value.strip() if value and value.strip() else None


def _to_rows(category: Optional[str], dish: _Dish) -> list[MenuItem]:
    """One row per price. 'Dal Makhani - Half / Full' at 'Rs 80 / 140' becomes two rows.

    Sizes may come in the dish name (local model) or in the portion field (Gemini); both are handled.
    """
    name, portion, price_text = dish.name.strip(), _blank(dish.portion), _blank(dish.price)
    if portion:
        portion = portion.strip("() ") or None
    # The local model writes a bare "1" (or the "4" from "Idli (4 pcs)") when no size is given;
    # a bare number that isn't already in the name, like Rasgulla "(2)", is a real quantity.
    if portion and portion.isdigit() and (portion == "1" or portion in name):
        portion = None
    prices = re.findall(r"\d+(?:\.\d+)?", price_text or "")
    if len(prices) >= 2:
        if portion and "/" in portion:
            base, sizes = name, [x.strip() for x in portion.split("/")]
        elif not portion and (match := re.match(r"^(.*?)\s*(?:[-–:]\s*|\(\s*)([^()\-–:]+/[^()\-–:]+?)\s*\)?$", name)):
            base, sizes = match.group(1), [x.strip() for x in match.group(2).split("/")]
        else:
            base, sizes = name, []
        if len(sizes) == len(prices):
            return [
                MenuItem(category=category, name=base, portion=size, price=float(p), price_text=price_text)
                for size, p in zip(sizes, prices)
            ]
    price = float(prices[0]) if len(prices) == 1 else None
    return [MenuItem(category=category, name=name, portion=portion, price=price, price_text=price_text)]


def _convert(out: _ModelOutput) -> Extraction:
    """Turn the model's compact output into flat rows, dropping the blanks and echoes small models produce."""
    items = [
        row
        for section in out.sections
        for dish in section.dishes
        if dish.name.strip()
        for row in _to_rows(_blank(section.category), dish)
    ]
    headings = {(s.category or "").strip().lower() for s in out.sections}
    return Extraction(
        business_name=_blank(out.business_name),
        cook_name=_blank(out.cook_name),
        phone_numbers=[p.strip() for p in out.phone_numbers if p.strip()],
        emails=[e.strip() for e in out.emails if e.strip()],
        address=_blank(out.address),
        social_handles=[s.strip() for s in out.social_handles if s.strip()],
        other_details=[
            d for d in out.other_details
            if d.value.strip() and d.label.lower() != "category" and d.value.strip().lower() not in headings
        ],
        menu_items=items,
    )


# Old NVIDIA drivers make Ollama fall back to Vulkan, which can crash the GPU runner.
# After the first crash we stay on the CPU for the rest of the session.
_cpu_only = os.environ.get("OLLAMA_CPU_ONLY") == "1"

# Small vision models sometimes get stuck repeating a line until Ollama aborts them.
# A mild repeat penalty prevents most loops; a retry with more randomness breaks the rest.
SAMPLING = {"temperature": 0.1, "repeat_penalty": 1.1, "repeat_last_n": 128}
RETRY_SAMPLING = {"temperature": 0.5, "repeat_penalty": 1.25, "repeat_last_n": 256}


def _is_repeat_loop(e: ollama.ResponseError) -> bool:
    return "repeat" in str(e.error).lower()


def _chat(images: list[bytes], sampling: dict = SAMPLING):
    global _cpu_only
    options = {"num_ctx": 8192, "num_predict": 4096} | sampling
    try:
        return ollama.chat(
            model=MODEL,
            messages=[{"role": "user", "content": PROMPT, "images": images}],
            format=_ModelOutput.model_json_schema(),
            think=False,
            keep_alive="30m",  # stay loaded between uploads instead of reloading each time
            options=options | ({"num_gpu": 0} if _cpu_only else {}),
        )
    except ollama.ResponseError as e:
        if _is_repeat_loop(e):
            if sampling is RETRY_SAMPLING:
                raise
            return _chat(images, RETRY_SAMPLING)
        if e.status_code != 500 or _cpu_only:
            raise
        _cpu_only = True  # GPU runner crashed
        return _chat(images, sampling)


def _gemini(images: list[bytes], api_key: str) -> _ModelOutput:
    # A busy model answers 503 within seconds, but retrying it costs ~30 s; moving straight to the next model is faster.
    client = genai.Client(
        api_key=api_key,
        http_options=genai_types.HttpOptions(timeout=90_000, retry_options=genai_types.HttpRetryOptions(attempts=1)),
    )
    contents = [genai_types.Part.from_bytes(data=img, mime_type="image/jpeg") for img in images] + [PROMPT]
    config = genai_types.GenerateContentConfig(
        response_mime_type="application/json", response_schema=_ModelOutput, temperature=0
    )
    busy = None
    for model in GEMINI_MODELS:
        try:
            response = client.models.generate_content(model=model.strip(), contents=contents, config=config)
        except genai_errors.ServerError as e:
            busy = e  # overloaded; try the next model
            continue
        except genai_errors.ClientError as e:
            if e.code == 429:
                busy = e  # this model's free quota is used up; try the next
                continue
            raise ExtractionError(f"Gemini rejected the request ({e.code}): {e.message}") from e
        if response.parsed is None:
            raise ExtractionError("Gemini's reply couldn't be read. Try again.")
        return response.parsed
    if isinstance(busy, genai_errors.ClientError):
        raise ExtractionError("Gemini's free limit is used up for now. Try again in a few minutes, or tomorrow.") from busy
    raise ExtractionError("Gemini is overloaded right now. Try again in a minute.") from busy


def _ollama(images: list[bytes]) -> _ModelOutput:
    try:
        response = _chat(images)
    except ollama.ResponseError as e:
        if e.status_code == 404:
            raise ExtractionError(f"Model '{MODEL}' is not installed. Run: ollama pull {MODEL}") from e
        if _is_repeat_loop(e):
            raise ExtractionError(
                "The model got stuck reading this image. Try a sharper, straight-on photo, "
                "or crop it into two halves and upload both."
            ) from e
        raise ExtractionError(f"Ollama error: {e.error}") from e
    except ConnectionError as e:
        raise ExtractionError("Ollama is not running. Start the Ollama app and try again.") from e

    if response.done_reason == "length":
        raise ExtractionError("The menu is too long for one pass. Try uploading fewer pages at a time.")
    try:
        return _ModelOutput.model_validate_json(response.message.content)
    except ValidationError as e:
        raise ExtractionError("The model's reply didn't match the expected format. Try again.") from e


def extract(images: list[bytes], gemini_api_key: Optional[str] = None) -> Extraction:
    """Read one or more images. Uses Gemini if a key is given, otherwise the local Ollama model."""
    if not images:
        raise ExtractionError("No images given.")
    prepared = [_prepare_image(d) for d in images]
    out = _gemini(prepared, gemini_api_key) if gemini_api_key else _ollama(prepared)
    return _convert(out)
