from enum import StrEnum


class SupportedLanguage(StrEnum):
    """ISO 639-1 language codes for supported Indian languages and English."""

    TELUGU = "te"
    HINDI = "hi"
    TAMIL = "ta"
    KANNADA = "kn"
    MALAYALAM = "ml"
    BENGALI = "bn"
    MARATHI = "mr"
    GUJARATI = "gu"
    PUNJABI = "pa"
    ODIA = "or"
    ASSAMESE = "as"
    URDU = "ur"
    ENGLISH = "en"
