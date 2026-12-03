"""Script step: one checked model call per segment, then the episode title and description."""
from .. import openrouter, prompts
from ..episode import StepError
from ..languages import LANGUAGES, script_share

ATTEMPTS = 3
MAX_NEWS_CHARS = 8000
MIN_SCRIPT_SHARE = 0.8


def check_segment(turns: list[dict], *, budget_words: int, language: str) -> list[str]:
    """Problems with one segment's turns; an empty list means the segment is usable."""
    if not isinstance(turns, list):
        return ["the answer has no list of turns"]
    if not all(isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("speaker", "text", "direction"))
               for t in turns):
        return ["every turn needs a speaker, a text and a direction"]
    problems = []
    if not 2 <= len(turns) <= prompts.MAX_TURNS:
        problems.append(f"the segment has {len(turns)} turns; write between 2 and {prompts.MAX_TURNS}")
    for i, t in enumerate(turns, 1):
        if t["speaker"] not in ("host1", "host2"):
            problems.append(f"turn {i} has the speaker {t['speaker']!r}; use host1 or host2")
        if not t["text"].strip():
            problems.append(f"turn {i} is empty")
        elif len(t["text"]) > prompts.MAX_TURN_CHARS:
            problems.append(f"turn {i} has {len(t['text'])} characters; keep every turn at most "
                            f"{prompts.MAX_TURN_CHARS}")
    speakers = [t["speaker"] for t in turns]
    run = next((i for i in range(len(speakers) - 2) if speakers[i] == speakers[i + 1] == speakers[i + 2]), None)
    if run is not None:
        problems.append(f"turns {run + 1} to {run + 3} are all by {speakers[run]}; never give one host three "
                        "turns in a row")
    if missing := [h for h in ("host1", "host2") if h not in speakers]:
        problems.append(f"there is no turn by {' or '.join(missing)}; both hosts must speak in every segment, "
                        "each at least once")
    text = " ".join(t["text"] for t in turns)
    words = len(text.split())
    if not budget_words / 2 <= words <= min(budget_words * 2, prompts.MAX_SEGMENT_WORDS):
        problems.append(f"the segment has {words} words; make it about {budget_words} words long")
    if script_share(text, language) < MIN_SCRIPT_SHARE:
        name = LANGUAGES[language].name
        problems.append(f"too many letters are not in the {name} writing system; write the whole dialogue in "
                        f"{name} and spell names in its letters too")
    return problems


def _ask(cfg, what: str, system: str, user: str, schema: dict, check) -> dict:
    """One model call, retried with the problems check() finds; StepError after ATTEMPTS answers."""
    prompt, problems = user, []
    for _ in range(ATTEMPTS):
        try:
            answer = openrouter.chat_json(cfg.models.text, system, prompt, schema,
                                          schema_name=what.replace(" ", "_"))
        except openrouter.BadAnswer as err:
            problems = [str(err)]
        except openrouter.OpenRouterError as err:
            raise StepError(f"the model call for the {what} failed: {err}") from err
        else:
            problems = check(answer)
            if not problems:
                return answer
        listed = "\n".join(f"- {p}" for p in problems)
        prompt = f"{user}\n\nYour previous answer was rejected:\n{listed}\nFix these problems and answer again."
    raise StepError(f"the model did not return a valid {what} in {ATTEMPTS} attempts: {'; '.join(problems)}")


def generate_segment(cfg, kind: str, user: str, *, budget_words: int) -> list[dict]:
    """The turns of one segment, checked; StepError naming the kind after ATTEMPTS bad answers."""
    def check(answer):
        turns = answer.get("turns") if isinstance(answer, dict) else None
        return check_segment(turns, budget_words=budget_words, language=cfg.podcast.language)

    return _ask(cfg, f"{kind} segment", prompts.system_prompt(cfg, kind), user, prompts.SEGMENT_SCHEMA,
                check)["turns"]


def _check_meta(answer) -> list[str]:
    title = answer.get("title") if isinstance(answer, dict) else None
    description = answer.get("description") if isinstance(answer, dict) else None
    if not isinstance(title, str) or not title.strip():
        return ["the title is empty"]
    if len(title.strip().splitlines()) > 1:
        return ["the title has more than one line; write it on one line"]
    if len(title.strip()) > prompts.MAX_TITLE_CHARS:
        return [f"the title has {len(title.strip())} characters; keep it within {prompts.MAX_TITLE_CHARS}"]
    if not isinstance(description, str):
        return ["the description is missing"]
    if len(description.strip()) > prompts.MAX_DESCRIPTION_CHARS:
        return [f"the description has {len(description.strip())} characters; keep it within "
                f"{prompts.MAX_DESCRIPTION_CHARS}"]
    return []


def _segment(cfg, ep, name: str, kind: str, user: str, budget_words: int) -> dict:
    path = f"script/{name}.json"
    if not ep.has(path):
        ep.write_json(path, {"kind": kind, "turns": generate_segment(cfg, kind, user, budget_words=budget_words)})
    return ep.read_json(path)


def run(cfg, ep, project_dir) -> None:
    items = ep.read_json("selected.json")
    budget = prompts.words_budget(cfg)
    n = len(items)
    news = []
    for i, item in enumerate(items):
        next_title = items[i + 1]["title"] if i + 1 < n else None
        user = prompts.news_prompt({**item, "text": item["text"][:MAX_NEWS_CHARS]}, next_title)
        news.append(_segment(cfg, ep, f"{i + 1:02d}_news", "news", user, budget["news"]))
    wrap = {}
    for kind, number in (("introduction", 0), ("conclusion", n + 1), ("outro", n + 2)):
        user = prompts.wrap_prompt(kind, items, news)
        wrap[kind] = _segment(cfg, ep, f"{number:02d}_{kind}", kind, user, budget[kind])
    segments = [wrap["introduction"], *news, wrap["conclusion"], wrap["outro"]]
    ep.write_json("script.json", {"segments": segments})
    if not ep.has("meta.json"):
        system, user = prompts.meta_prompt(cfg, items, segments)
        answer = _ask(cfg, "title and description", system, user, prompts.META_SCHEMA, _check_meta)
        ep.write_json("meta.json", {"title": answer["title"].strip(), "description": answer["description"].strip()})
