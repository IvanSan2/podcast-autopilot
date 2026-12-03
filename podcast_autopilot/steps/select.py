"""Select step: one model call picks the most interesting items from items.json."""
from .. import openrouter, prompts
from ..episode import StepError

ATTEMPTS = 3
MAX_CANDIDATES = 200  # a busy month of many sources would otherwise make one huge, costly prompt


def validate_picks(picks: list[dict], n_items: int, want: int) -> list[int]:
    if any(not isinstance(p, dict) or "index" not in p for p in picks):
        raise ValueError("a pick has no index")
    indexes = [p["index"] for p in picks]
    if len(indexes) != want:
        raise ValueError(f"expected exactly {want} picks, got {len(indexes)}")
    for i in indexes:
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < n_items:
            raise ValueError(f"index {i!r} is not an item number between 0 and {n_items - 1}")
    if len(set(indexes)) != len(indexes):
        raise ValueError("an index was picked twice")
    return indexes


def run(cfg, ep, project_dir) -> None:
    items = ep.read_json("items.json")[:MAX_CANDIDATES]  # collect writes them newest first
    want = min(cfg.podcast.news_count, len(items))
    if len(items) <= cfg.podcast.news_count:
        ep.write_json("selected.json", items)
        return
    system, user = prompts.select_prompt(cfg, items)
    prompt, reason = user, ""
    for _ in range(ATTEMPTS):
        try:
            answer = openrouter.chat_json(cfg.models.text, system, prompt, prompts.SELECT_SCHEMA,
                                          schema_name="selection")
            indexes = validate_picks(answer.get("picks", []) if isinstance(answer, dict) else [],
                                     len(items), want)
            break
        except (openrouter.BadAnswer, ValueError, KeyError, TypeError) as err:  # before its base class below
            reason = str(err)
        except openrouter.OpenRouterError as err:
            raise StepError(f"the model call failed: {err}") from err
        prompt = f"{user}\n\nYour previous answer was rejected: {reason}. Fix this and answer again."
    else:
        raise StepError(f"the model did not return a valid selection in {ATTEMPTS} attempts: {reason}")
    ep.write_json("selected.json", [items[i] for i in indexes])
