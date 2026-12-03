import pytest

from podcast_autopilot import catalog
from podcast_autopilot.config import Models


def test_ids_are_unique_and_groups_are_known():
    ids = [m.id for m in catalog.TEXT] + [m.id for m in catalog.VOICE]
    assert len(ids) == len(set(ids))
    assert {m.tier for m in catalog.TEXT} == set(catalog.TIERS)
    assert {m.mode for m in catalog.VOICE} == set(catalog.MODES)
    assert {m.priced for m in catalog.VOICE} <= {"chars", "audio_tokens"}


def test_the_default_models_are_on_the_list():
    defaults = Models()
    assert defaults.text in {m.id for m in catalog.TEXT}
    listed = {(m.mode, m.id) for m in catalog.VOICE}
    assert ("dialogue", defaults.voice_dialogue) in listed and ("per_line", defaults.voice_per_line) in listed


def test_text_price_is_per_million_tokens():
    assert catalog.text_price({"prompt": "0.000004", "completion": "0.00002"}) == "$4 in / $20 out per 1M tokens"
    assert catalog.text_price({"prompt": "0.0000001", "completion": "0.0000005"}) == "$0.10 in / $0.50 out per 1M tokens"


@pytest.mark.parametrize("pricing", [None, {}, "free", {"prompt": "0.000004"}, {"prompt": "free", "completion": "x"},
                                     {"prompt": "0", "completion": "0"}, {"prompt": "-1", "completion": "0.1"},
                                     {"prompt": "inf", "completion": "1e999"}, {"prompt": "nan", "completion": "1"}])
def test_no_text_price_rather_than_a_wrong_one(pricing):
    assert catalog.text_price(pricing) is None


def test_voice_price_is_an_estimate_per_minute():
    by_chars = catalog.VoiceModel("a/tts", "A", "per_line", "chars")
    by_tokens = catalog.VoiceModel("g/tts", "G", "dialogue", "audio_tokens")
    assert catalog.voice_price(by_chars, {"prompt": "0.0001"}) == "about 8.1¢ per minute"  # 810 characters a minute
    assert catalog.voice_price(by_tokens, {"prompt": "0.0000005", "completion": "0.00001"}) \
        == "about 1.5¢ per minute"  # 25 audio tokens a second


@pytest.mark.parametrize("pricing", [None, {}, {"prompt": "0"}, {"completion": "x"},
                                     {"prompt": "inf", "completion": "inf"}, {"prompt": "nan", "completion": "nan"}])
def test_no_voice_price_rather_than_a_wrong_one(pricing):
    for priced in ("chars", "audio_tokens"):
        assert catalog.voice_price(catalog.VoiceModel("a/tts", "A", "per_line", priced), pricing) is None


@pytest.mark.parametrize("handed_back, model", [
    ("x-ai/grok-4.7", "x-ai/grok-4.7"),                                    # a listed id
    ("Grok 4.7 · Mid · $2 in / $6 out per 1M tokens", "x-ai/grok-4.7"),    # this list's label
    ("Grok 4.7 · Mid · $9 in / $9 out per 1M tokens", "x-ai/grok-4.7"),    # a label drawn with other prices
    ("Grok 4.7 · Mid", "x-ai/grok-4.7"),                                   # a label drawn without prices
    ("someone/new-model · Custom", "someone/new-model"),                   # the label of a typed model
    ("  someone/new-model ", "someone/new-model"),                         # a typed id
    ("Mid · Grok 4.7 · $2 / $6 per 1M tokens", "x-ai/grok-4.7"),           # the older label that was once saved
    ("Custom · someone/new-model", "someone/new-model"),                   # the older label of a typed model
    ("Some Model · Mid", "Some Model · Mid"),                              # nothing known in it: left for the settings to refuse
])
def test_a_label_is_never_taken_for_a_model_id(handed_back, model):
    assert catalog.text_model_id(handed_back) == model


def test_labels_and_ids_agree_for_every_listed_model():
    for listed in catalog.TEXT:
        shown = catalog.label(listed.name, catalog.TIERS[listed.tier], "$1 in / $2 out per 1M tokens")
        assert catalog.text_model_id(shown) == listed.id
