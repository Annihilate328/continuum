"""Rank verified history by similarity to a goal."""

from unicodedata import normalize


def _normalize(goal):
    return "".join(normalize("NFKC", goal).casefold().split())


def _bigrams(text):
    return {text[index:index + 2] for index in range(len(text) - 1)}


def rank(goal, records):
    """Return up to three candidates without exposing their goal text."""
    goal = _normalize(goal)
    if not goal:
        return []

    goal_bigrams = _bigrams(goal)
    candidates = []
    for record in records:
        previous_goal = _normalize(record["goal"])
        if not previous_goal:
            continue

        exact = previous_goal == goal
        if exact:
            score = 100
        else:
            previous_bigrams = _bigrams(previous_goal)
            shared = len(goal_bigrams & previous_bigrams)
            if shared < 4:
                continue
            total = len(goal_bigrams | previous_bigrams)
            # Compare against 0.32 exactly and round down only for the score.
            if shared * 25 < total * 8:
                continue
            score = shared * 100 // total

        candidates.append({"id": record["id"], "score": score, "exact": exact})

    candidates.sort(key=lambda item: (item["exact"], item["score"], item["id"]), reverse=True)
    return candidates[:3]
