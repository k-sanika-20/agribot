"""
Language detection & translation.

The report specifies Google Cloud Translate for detection/translation. To keep
AgriBot runnable without a billed Google Cloud project, this module uses the
free `langdetect` + `deep-translator` (Google Translate web front-end) stack
by default. If you provision Google Cloud credentials, swap the
`_translate_via_google_cloud` / detection calls back in — the function
signatures below are the integration seam.
"""
from langdetect import detect_langs, DetectorFactory
from deep_translator import GoogleTranslator
from app.logger import get_logger

DetectorFactory.seed = 0  # deterministic langdetect results
logger = get_logger(__name__)

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "mr": "Marathi", "ta": "Tamil",
    "te": "Telugu", "kn": "Kannada", "gu": "Gujarati", "bn": "Bengali",
    "pa": "Punjabi", "ml": "Malayalam", "or": "Odia", "ur": "Urdu",
    "as": "Assamese",
}


_CONFIDENCE_THRESHOLD = 0.85

# Unicode blocks of Indian scripts. A message written in one of these is
# classified by its script, which is exact even for one-word messages.
_SCRIPTS = [
    ((0x0900, 0x097F), "hi"),  # Devanagari (Hindi / Marathi)
    ((0x0980, 0x09FF), "bn"),  # Bengali / Assamese
    ((0x0A00, 0x0A7F), "pa"),  # Gurmukhi
    ((0x0A80, 0x0AFF), "gu"),
    ((0x0B00, 0x0B7F), "or"),
    ((0x0B80, 0x0BFF), "ta"),
    ((0x0C00, 0x0C7F), "te"),
    ((0x0C80, 0x0CFF), "kn"),
    ((0x0D00, 0x0D7F), "ml"),
    ((0x0600, 0x06FF), "ur"),  # Arabic script (Urdu)
]


_HINDI_MARKERS = {"है", "हैं", "क्या", "की", "के", "में", "होगी", "होगा", "नहीं", "और", "कैसे", "कितना", "मुझे"}
_MARATHI_MARKERS = {"आहे", "आहेत", "काय", "चा", "ची", "चे", "मध्ये", "होईल", "नाही", "आणि", "कसे", "किती", "मला"}


def _script_language(text: str) -> str | None:
    counts: dict[str, int] = {}
    for ch in text:
        cp = ord(ch)
        for (lo, hi), lang in _SCRIPTS:
            if lo <= cp <= hi:
                counts[lang] = counts.get(lang, 0) + 1
                break
    if not counts:
        return None
    lang = max(counts, key=counts.get)
    if lang == "hi":
        # Function words separate Hindi from Marathi even in 3-word messages,
        # where langdetect's n-gram statistics are unreliable.
        words = set(text.replace("?", " ").replace("।", " ").split())
        hindi = len(words & _HINDI_MARKERS)
        marathi = len(words & _MARATHI_MARKERS)
        if hindi != marathi:
            return "hi" if hindi > marathi else "mr"
    if lang in ("hi", "bn"):
        # Same script, several languages: let langdetect split hi/mr, bn/as.
        try:
            guess = detect_langs(text)[0].lang
            if guess in LANGUAGE_NAMES:
                return guess
        except Exception:  # noqa: BLE001
            pass
    return lang


def detect_language(text: str) -> str:
    """
    Returns an ISO-639-1 language code, defaulting to English on failure.

    langdetect is a statistical n-gram detector and is notoriously unreliable
    on very short strings (e.g. "Hello, how are you?" can score higher for
    Somali than English). To keep AgriBot's UX solid on short chat messages,
    we only trust the top guess when it's confident; otherwise, if English is
    among the candidates at all, we prefer it (the app's default/majority
    language), else fall back to the top guess.
    """
    text = (text or "").strip()
    if not text:
        return "en"
    script_lang = _script_language(text)
    if script_lang:
        return script_lang
    try:
        candidates = detect_langs(text)
        if not candidates:
            return "en"
        # Latin-script text: AgriBot only serves English among Latin-script
        # languages, so a guess like 'fi' for "hello" is treated as English.
        best = candidates[0]
        if best.lang in LANGUAGE_NAMES and best.prob >= _CONFIDENCE_THRESHOLD:
            return best.lang
        return "en"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Language detection failed (%s); defaulting to English.", exc)
        return "en"


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)


def translate_text(text: str, target_language: str, source_language: str = "auto") -> str:
    """
    Translate text using GoogleTranslator (deep-translator). No API key required.

    The underlying free endpoint occasionally hiccups and hands back an HTML
    error page instead of raising — retried once before falling back to the
    original text.
    """
    text = (text or "").strip()
    if not text:
        return text
    if source_language == target_language:
        return text
    for attempt in range(2):
        try:
            result = GoogleTranslator(source=source_language, target=target_language).translate(text)
            if result and "That’s an error" not in result and "That's an error" not in result:
                return result
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Translation attempt %d failed (%s -> %s): %s",
                attempt + 1, source_language, target_language, exc,
            )
    # The free web endpoint is often blocked from cloud hosts: ask the LLM.
    translated = _translate_via_llm(text, target_language)
    if translated:
        return translated
    logger.error("Translation failed (%s -> %s) after retries; returning original text.",
                 source_language, target_language)
    return text


def _translate_via_llm(text: str, target_language: str) -> str | None:
    from app.services.llm_service import _get_client, chat_completion
    if _get_client() is None:
        return None
    result = chat_completion(
        "You are a translator. Translate the user's text into "
        f"{language_name(target_language)}. Keep numbers, units and names. "
        "Reply with the translation only.",
        text, temperature=0.0,
    )
    return None if result.startswith("Sorry, I ran into an error") else result


def translate_to_english(text: str) -> str:
    return translate_text(text, target_language="en")


def translate_from_english(text: str, target_language: str) -> str:
    return translate_text(text, source_language="en", target_language=target_language)
