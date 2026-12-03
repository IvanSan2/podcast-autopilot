from podcast_autopilot.languages import LANGUAGES, script_share


def test_supported_languages():
    assert set(LANGUAGES) == {"en", "ru", "he", "es", "de", "fr", "pt", "it", "uk", "pl", "tr", "ar", "hi"}


def test_each_sample_is_in_its_own_script():
    for code, lang in LANGUAGES.items():
        assert script_share(lang.sample, code) >= 0.9, code


def test_script_share_tells_scripts_apart():
    assert script_share("Привет, мир", "he") == 0.0
    assert script_share("Привет, мир", "ru") == 1.0
    assert script_share("123 !?", "ru") == 0.0  # digits and punctuation are not letters
    assert script_share("Привет 123, мир!", "ru") == 1.0
