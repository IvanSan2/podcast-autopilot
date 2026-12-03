"""Supported podcast languages and a script check for generated text."""
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    scripts: tuple[str, ...]  # prefixes of Unicode character names
    sample: str  # roughly "Hello, this is a voice check."


def _lang(code, name, script, sample):
    return Language(code, name, (script,), sample)


LANGUAGES: dict[str, Language] = {
    lang.code: lang
    for lang in (
        _lang("en", "English", "LATIN", "Hello, this is a voice check."),
        _lang("ru", "Russian", "CYRILLIC", "Привет, это проверка голоса."),
        _lang("he", "Hebrew", "HEBREW", "שלום, זו בדיקת קול."),
        _lang("es", "Spanish", "LATIN", "Hola, esto es una prueba de voz."),
        _lang("de", "German", "LATIN", "Hallo, das ist ein Stimmtest."),
        _lang("fr", "French", "LATIN", "Bonjour, ceci est un test de voix."),
        _lang("pt", "Portuguese", "LATIN", "Olá, este é um teste de voz."),
        _lang("it", "Italian", "LATIN", "Ciao, questa è una prova della voce."),
        _lang("uk", "Ukrainian", "CYRILLIC", "Привіт, це перевірка голосу."),
        _lang("pl", "Polish", "LATIN", "Cześć, to jest test głosu."),
        _lang("tr", "Turkish", "LATIN", "Merhaba, bu bir ses denemesi."),
        _lang("ar", "Arabic", "ARABIC", "مرحبا، هذا اختبار للصوت."),
        _lang("hi", "Hindi", "DEVANAGARI", "नमस्ते, यह आवाज़ की जाँच है।"),
    )
}


def script_share(text: str, code: str) -> float:
    """Share of the alphabetic characters in `text` that belong to the language's script."""
    scripts = LANGUAGES[code].scripts
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    hits = sum(unicodedata.name(c, "").startswith(scripts) for c in letters)
    return hits / len(letters)
