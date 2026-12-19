"""Automatic multilingual language detection and neural TTS voice routing."""

from __future__ import annotations

import re

# Hinglish word list adapted from OpenUltron (Apache-2.0, src/ultron/ultron_voice.py)
_HINGLISH = set(
    "hai hain tha thi nahi nahin kya kyun kyon haan aur toh bhi abhi kuch koi baat kar karo "
    "karna karenge karunga raha rahi rahe gaya gayi bolo batao theek thik accha acha aap tum "
    "mujhe aapka aapki aapko kaise kaisa kab kahan yeh woh mein ka ki ke ko se ne lekin "
    "kyunki bahut zyada thoda thodi chahiye sakta sakte hoga hogi baad pehle aaj kal".split()
)

# Best natural Edge neural voice per ISO-639-1 language code
EDGE_VOICES: dict[str, str] = {
    "en": "en-GB-RyanNeural",
    "hi": "hi-IN-MadhurNeural",
    "mr": "mr-IN-ManoharNeural",
    "ta": "ta-IN-ValluvarNeural",
    "te": "te-IN-MohanNeural",
    "bn": "bn-IN-BashkarNeural",
    "gu": "gu-IN-NiranjanNeural",
    "kn": "kn-IN-GaganNeural",
    "ml": "ml-IN-MidhunNeural",
    "pa": "pa-IN-OjasNeural",
    "ur": "ur-PK-AsadNeural",
    "es": "es-ES-AlvaroNeural",
    "fr": "fr-FR-HenriNeural",
    "de": "de-DE-ConradNeural",
    "it": "it-IT-DiegoNeural",
    "pt": "pt-BR-AntonioNeural",
    "ru": "ru-RU-DmitryNeural",
    "ar": "ar-SA-HamedNeural",
    "ja": "ja-JP-KeitaNeural",
    "zh": "zh-CN-YunxiNeural",
    "ko": "ko-KR-InJoonNeural",
    "nl": "nl-NL-MaartenNeural",
    "tr": "tr-TR-AhmetNeural",
}

LANGUAGE_NAMES: dict[str, str] = {
    "auto": "Auto",
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
    "bn": "Bengali",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "ar": "Arabic",
    "ja": "Japanese",
    "zh": "Chinese",
    "ko": "Korean",
    "nl": "Dutch",
    "tr": "Turkish",
}

# Lightweight common-word markers for Latin-script European languages
_LATIN_MARKERS: dict[str, set[str]] = {
    "es": {"hola", "como", "estas", "que", "por", "para", "gracias", "buenos", "dias", "tengo", "puedes", "esta"},
    "fr": {"bonjour", "merci", "comment", "avec", "pour", "dans", "suis", "est", "pas", "vous", "oui", "non"},
    "de": {"hallo", "danke", "wie", "ich", "und", "nicht", "das", "der", "die", "ist", "bitte", "guten"},
    "pt": {"ola", "obrigado", "como", "voce", "nao", "para", "com", "isso", "bom", "dia", "tudo", "bem"},
    "it": {"ciao", "grazie", "come", "sono", "non", "per", "che", "buongiorno", "questo", "molto"},
}


def detect_language(text: str) -> str:
    """Fast zero-dependency language detection via Unicode scripts & word cues."""
    if not text or not text.strip():
        return "en"

    # Script checks (exact & instant)
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[\u0900-\u097f]", text):
        # Simple Marathi vs Hindi cue inside Devanagari
        if any(w in text for w in ("आहे", "नाही", "मला", "कसे", "काय", "तू", "तुम्ही")):
            return "mr"
        return "hi"
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    if re.search(r"[\u0c00-\u0c7f]", text):
        return "te"
    if re.search(r"[\u0980-\u09ff]", text):
        return "bn"
    if re.search(r"[\u0a80-\u0aff]", text):
        return "gu"
    if re.search(r"[\u0c80-\u0cff]", text):
        return "kn"
    if re.search(r"[\u0d00-\u0d7f]", text):
        return "ml"
    if re.search(r"[\u0a00-\u0a7f]", text):
        return "pa"
    if re.search(r"[\u0600-\u06ff]", text):
        if any(ch in text for ch in ("ے", "ں", "ٹ", "ڈ", "ڑ")):
            return "ur"
        return "ar"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"

    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return "en"

    hi_hits = sum(w in _HINGLISH for w in words)
    if hi_hits >= 2 and hi_hits >= 0.25 * len(words):
        return "hi"

    best_lang = "en"
    best_hits = 0
    for code, markers in _LATIN_MARKERS.items():
        hits = sum(w in markers for w in words)
        if hits >= 2 and hits > best_hits:
            best_hits = hits
            best_lang = code
    return best_lang


def voice_for_language(lang_code: str, default_english: str = "en-GB-RyanNeural") -> str:
    code = (lang_code or "en").lower().split("-")[0]
    if code == "en":
        return default_english
    return EDGE_VOICES.get(code, default_english)


def language_label(lang_code: str) -> str:
    code = (lang_code or "en").lower().split("-")[0]
    return LANGUAGE_NAMES.get(code, code.upper())


def language_instruction(lang_code: str) -> str:
    """Return a concise system instruction matching the user's detected language."""
    code = (lang_code or "en").lower().split("-")[0]
    if code == "en":
        return ""
    name = language_label(code)
    return f" Respond naturally in {name} (matching the user's language)."
