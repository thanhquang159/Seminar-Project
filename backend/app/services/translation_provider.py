"""DeepL translation adapter for POI source content."""

from urllib.parse import urlencode

import httpx

from app.core.config import settings

DEEPL_TARGET_LANGUAGES = {
    "en": "EN-US",
    "zh": "ZH",
    "ja": "JA",
    "ko": "KO",
}
TIMEOUT_SECONDS = 20


class TranslationConfigurationError(RuntimeError):
    """Raised when DeepL credentials are missing."""


class TranslationProviderError(RuntimeError):
    """Raised when DeepL fails or returns an invalid response."""


async def translate_poi(name: str, description: str, target_lang: str) -> dict[str, str]:
    """Translate the non-empty source fields without persisting any content."""
    target_code = DEEPL_TARGET_LANGUAGES.get(target_lang)
    if target_code is None:
        raise ValueError("Ngôn ngữ đích chưa được DeepL hỗ trợ")

    auth_key = settings.DEEPL_AUTH_KEY.strip()
    if not auth_key:
        raise TranslationConfigurationError("Chưa cấu hình DEEPL_AUTH_KEY")
    host = "api-free.deepl.com" if auth_key.endswith(":fx") else "api.deepl.com"

    texts = [name]
    has_description = bool(description)
    if has_description:
        texts.append(description)
    form_data = [
        ("auth_key", auth_key),
        ("source_lang", "VI"),
        ("target_lang", target_code),
        *(("text", value) for value in texts),
    ]

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.post(
                f"https://{host}/v2/translate",
                content=urlencode(form_data).encode("utf-8"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
            payload = response.json()
    except TranslationConfigurationError:
        raise
    except httpx.TimeoutException:
        raise TranslationProviderError("DeepL không phản hồi trong thời gian cho phép") from None
    except httpx.HTTPStatusError as exc:
        raise TranslationProviderError(
            f"DeepL trả về lỗi HTTP {exc.response.status_code}"
        ) from None
    except httpx.HTTPError:
        raise TranslationProviderError("Không thể kết nối tới DeepL") from None
    except ValueError:
        raise TranslationProviderError("DeepL trả về dữ liệu không hợp lệ") from None

    translations = payload.get("translations") if isinstance(payload, dict) else None
    if not isinstance(translations, list) or len(translations) != len(texts):
        raise TranslationProviderError("DeepL trả về thiếu nội dung bản dịch")
    translated_texts = [item.get("text") if isinstance(item, dict) else None for item in translations]
    if any(not isinstance(value, str) for value in translated_texts):
        raise TranslationProviderError("DeepL trả về nội dung bản dịch không hợp lệ")
    if not translated_texts[0].strip():
        raise TranslationProviderError("DeepL trả về tên địa điểm trống")

    return {
        "name": translated_texts[0],
        "description": translated_texts[1] if has_description else "",
    }
