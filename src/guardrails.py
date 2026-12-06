"""
Guardrails for the music agent: checks on what goes into and comes out of the LLM.

- check_request:       the listener's text (empty, too long, control characters)
- check_profile:       the LLM's profile (required keys, types, energy range, labels
                       that exist in the catalog)
- check_results:       rule-based critique of the recommendations against the profile
- check_explanations:  the LLM's explanations (one per song, no invented sources)
"""

import re
from typing import Dict, List, Set, Tuple

try:
    import src.recommender as rec
except ImportError:  # running from inside src/
    import recommender as rec

MAX_REQUEST_CHARS = 500
INSTRUMENTAL_MIN = 0.5    # below this a song is treated as having vocals
ENERGY_TOLERANCE = 0.35   # a pick further than this from the target energy is flagged
WEAK_MATCH_RATIO = 0.5    # best song under 50% of the maximum score is a weak match
MAX_EXPLANATION_CHARS = 600
CITATION = re.compile(r"\[([a-z_]+:[^\]]+)\]")
PROFILE_KEYS = ("genre", "mood", "energy", "likes_acoustic", "wants_instrumental")


def check_request(text: str) -> Tuple[str, List[str]]:
    """Cleans the request; returns (text, notes) or raises ValueError if it is unusable."""
    if not isinstance(text, str):
        raise ValueError("the request must be text")
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not re.search(r"[A-Za-z]", cleaned):
        raise ValueError("please describe the music you want, e.g. 'calm music for studying'")
    notes = []
    if len(cleaned) > MAX_REQUEST_CHARS:
        cleaned = cleaned[:MAX_REQUEST_CHARS]
        notes.append(f"Your request was shortened to its first {MAX_REQUEST_CHARS} characters.")
    return cleaned, notes


def clean_profile(raw: Dict) -> Dict:
    """Keeps only the keys the recommender uses; optional preferences left as None are dropped."""
    profile = {key: raw.get(key) for key in PROFILE_KEYS}
    for key in ("likes_acoustic", "wants_instrumental"):
        if profile[key] is None:
            del profile[key]
    return profile


def check_profile(profile: Dict, genres: Set[str], moods: Set[str]) -> Dict:
    """Validates a profile for the recommender; returns it or raises ValueError explaining why."""
    rec.validate_prefs(profile)  # required keys, non-empty labels, energy 0-1
    for key, allowed in (("genre", genres), ("mood", moods)):
        label = "".join(rec._words(profile[key]))
        if label != rec.ANY and label not in {"".join(rec._words(a)) for a in allowed}:
            raise ValueError(f"{key} {profile[key]!r} is not in the catalog; "
                             f"use one of: {', '.join(sorted(allowed))}, or 'any'")
    for key in ("likes_acoustic", "wants_instrumental"):
        if key in profile and not isinstance(profile[key], bool):
            raise ValueError(f"{key} must be true, false or null, got {profile[key]!r}")
    profile["energy"] = float(profile["energy"])
    return profile


def check_results(profile: Dict, recommendations: List[Tuple[Dict, float, str]]) -> List[str]:
    """Rule-based critique: lists every way the picks fail the profile (empty = all good)."""
    if not recommendations:
        return ["No songs were recommended."]
    issues = []
    if is_unspecified(profile):
        issues.append("The request names no genre, mood or sound preference, so these picks "
                      "are a guess based on energy alone.")
    best = rec.max_score(profile)
    top_score = recommendations[0][1]
    if top_score < WEAK_MATCH_RATIO * best:
        issues.append(f"Weak match: the best song scores {top_score:.2f} of {best:.2f}; "
                      "nothing in the catalog fits this request well.")

    genre_words = rec._words(profile["genre"])
    if not rec._is_any(profile["genre"]) and not any(
            rec._labels_match(rec._words(song["genre"]), genre_words) for song, _, _ in recommendations):
        issues.append(f"None of the picks are {profile['genre']}.")

    target = float(profile["energy"])
    for rank, (song, _, _) in enumerate(recommendations, start=1):
        label = f"#{rank} {song['title']}"
        gap = abs(song["energy"] - target)
        if gap > ENERGY_TOLERANCE:
            issues.append(f"{label} has energy {song['energy']:.2f}, far from the target {target:.2f}.")
        instrumentalness = song.get("instrumentalness", 0.0)
        if profile.get("wants_instrumental") is True and instrumentalness < INSTRUMENTAL_MIN:
            issues.append(f"{label} has vocals (instrumentalness {instrumentalness:.2f}).")
        if profile.get("wants_instrumental") is False and instrumentalness >= INSTRUMENTAL_MIN:
            issues.append(f"{label} is mostly instrumental (instrumentalness {instrumentalness:.2f}).")
        if profile.get("likes_acoustic") is True and song["acousticness"] < 0.3:
            issues.append(f"{label} is not acoustic (acousticness {song['acousticness']:.2f}).")
        if profile.get("likes_acoustic") is False and song["acousticness"] > 0.7:
            issues.append(f"{label} is acoustic (acousticness {song['acousticness']:.2f}).")
    return issues


def is_unspecified(profile: Dict) -> bool:
    """True when the profile has no genre, mood or optional preference: only energy is left."""
    return (rec._is_any(profile["genre"]) and rec._is_any(profile["mood"])
            and not any(key in profile for key in ("likes_acoustic", "wants_instrumental")))


def confidence(profile: Dict, top_score: float) -> float:
    """Top score as a share of the best possible score (0-1).

    A profile with only an energy target is measured against a full genre + mood
    match, so a guess never looks like a confident answer.
    """
    best = rec.max_score(profile)
    if is_unspecified(profile):
        best += rec.GENRE_WEIGHT + rec.MOOD_WEIGHT
    return round(top_score / best, 2)


def check_explanations(payload: Dict, song_ids: List[int],
                       passage_ids: Set[str]) -> Tuple[Dict[int, str], str, List[str]]:
    """Validates the LLM's explanations.

    Returns (explanations by song id, summary, problems). Citations of notes that
    were never retrieved are removed and reported, so the output can't claim a
    source it didn't have. Any structural problem means the caller should fall
    back to the rule-based explanations.
    """
    problems = []
    picks = payload.get("picks") if isinstance(payload, dict) else None
    if not isinstance(picks, list):
        return {}, "", ["explanations are missing"]

    explanations = {}
    for item in picks:
        song_id, why = item.get("song_id"), str(item.get("why", "")).strip()
        if song_id not in song_ids:
            problems.append(f"explanation for unknown song id {song_id!r}")
            continue
        if not why:
            problems.append(f"empty explanation for song {song_id}")
            continue
        for cited in set(CITATION.findall(why)):
            if cited not in passage_ids:
                problems.append(f"removed citation of unknown note [{cited}]")
                why = why.replace(f"[{cited}]", "").replace("  ", " ")
        explanations[song_id] = why[:MAX_EXPLANATION_CHARS]

    missing = [i for i in song_ids if i not in explanations]
    if missing:
        problems.append(f"no explanation for song ids {missing}")
    summary = str(payload.get("summary", "")).strip()[:MAX_EXPLANATION_CHARS]
    return explanations, summary, problems


def is_fatal(problems: List[str]) -> bool:
    """Removed citations are fixed in place; anything else means falling back."""
    return any(not p.startswith("removed citation") for p in problems)
