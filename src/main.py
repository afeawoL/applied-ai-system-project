"""
Command line runner for the music recommender.

    python -m src.main --ask "calm music for studying"   AI agent mode (plain-English request)
    python -m src.main --setup                           choose an AI backend (Gemini, Ollama, llama.cpp)
    python -m src.main --check                           show whether the AI backend is ready
    python -m src.main                                   the four standard taste profiles
    python -m src.main --edge-cases                      the adversarial profiles
"""

import argparse
import json
import logging
import os
import re
import textwrap
from pathlib import Path

try:
    import src.recommender as rec  # python -m src.main
    from src import setup_llm
    from src.agent import LOG_DIR, AgentResult, MusicAgent
    from src.llm import client_from_env
except ImportError:
    import recommender as rec  # python src/main.py
    import setup_llm
    from agent import LOG_DIR, AgentResult, MusicAgent
    from llm import client_from_env

load_songs, recommend_songs = rec.load_songs, rec.recommend_songs

# Resolve the CSVs relative to this file so the app runs from any folder
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SONGS_CSV = DATA_DIR / "songs.csv"                    # 1,200 real Spotify tracks
ORIGINAL_SONGS_CSV = DATA_DIR / "songs_original.csv"  # the 20 made-up songs from Module 3

WIDTH = 64
BAR_WIDTH = 20
# Warn when even the best song scores under half of what was possible
WEAK_MATCH_RATIO = 0.5
# Splits "genre match: lofi (+2.00)" into ("genre match: lofi", "+2.00")
REASON_PATTERN = re.compile(r"^(.*) \(([+-][\d.]+)\)$")


# Taste profile: a late-night study listener who wants calm, focused,
# mostly acoustic background music. Keys match what score_song() reads.
STUDY_LISTENER = {
    "genre": "lofi",             # favorite genre: +2.0 exact match, +1.0 partial
    "mood": "focused",           # favorite mood: +1.0 match
    "energy": 0.40,              # target energy (0-1): closer = more points
    "likes_acoustic": True,      # prefers acoustic over produced sound
    "wants_instrumental": True,  # no vocals while studying
}

# Standard listener profiles, run by default
PROFILES = {
    "high-energy-pop": {
        "genre": "pop",
        "mood": "happy",
        "energy": 0.90,
        "likes_acoustic": False,
    },
    "chill-lofi": {
        "genre": "lofi",
        "mood": "chill",
        "energy": 0.35,
        "likes_acoustic": True,
    },
    "deep-intense-rock": {
        "genre": "rock",
        "mood": "intense",
        "energy": 0.92,
        "likes_acoustic": False,
    },
    "late-night-study": STUDY_LISTENER,
}

# Adversarial profiles that probe weak spots in the scoring (run with --edge-cases)
EDGE_CASE_PROFILES = {
    # Conflict: sad songs in the catalog are all low energy
    "sad-but-energetic": {"genre": "folk", "mood": "sad", "energy": 0.90},
    # Conflict: the only classical song is very acoustic
    "instrumental-not-acoustic": {
        "genre": "classical",
        "mood": "melancholy",
        "energy": 0.20,
        "likes_acoustic": False,
        "wants_instrumental": True,
    },
    # Nothing matches: ranking falls back to energy alone (flagged as a weak match)
    "unknown-genre-and-mood": {"genre": "polka", "mood": "silly", "energy": 0.50},
    # Substring trick: "" used to be "inside" every genre (now rejected as empty)
    "empty-genre": {"genre": "", "mood": "happy", "energy": 0.80},
    # Substring trick: "o" used to match lofi, pop, rock... (now whole words only)
    "one-letter-genre": {"genre": "o", "mood": "chill", "energy": 0.50},
    # Formatting: capital letter and trailing space (now ignored)
    "messy-genre-text": {"genre": "Lofi ", "mood": "chill", "energy": 0.35},
    # Spelling: "lo-fi" vs. "lofi" (hyphens now ignored)
    "alternate-spelling": {"genre": "lo-fi", "mood": "chill", "energy": 0.35},
    # Out of range: energy outside 0-1 (now rejected)
    "energy-out-of-range": {"genre": "metal", "mood": "angry", "energy": 1.50},
    # Wrong type: energy given as text (now converted to a number)
    "energy-as-text": {"genre": "pop", "mood": "happy", "energy": "0.8"},
    # Missing key: no mood (now a clear error instead of a crash)
    "missing-mood": {"genre": "pop", "energy": 0.80},
}


max_score = rec.max_score


def score_bar(score: float, best: float) -> str:
    """Draws a bar like ███████████████░░░░░ showing score out of best."""
    filled = min(max(round(BAR_WIDTH * score / best), 0), BAR_WIDTH)
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def print_profile(name: str, user_prefs: dict) -> None:
    print("=" * WIDTH)
    print("🎵  MUSIC RECOMMENDER".center(WIDTH))
    print("=" * WIDTH)
    print(f"Profile: {name}")
    for key, value in user_prefs.items():
        print(f"  {key.replace('_', ' '):<20} {value}")


def print_recommendation(rank: int, song: dict, score: float, explanation: str, best: float,
                         comment: str = "") -> None:
    print("-" * WIDTH)
    print(f"#{rank}  {song['title']}  ·  {song['artist']}")
    print(f"    {song['genre']} / {song['mood']}")
    print(f"    Score {score:.2f} / {best:.2f}  {score_bar(score, best)}")
    if comment:
        print(textwrap.fill(comment, WIDTH, initial_indent="    💬 ", subsequent_indent="       "))
    print("    Why:")
    for reason in explanation.split("; "):
        match = REASON_PATTERN.match(reason)
        if match:
            text, points = match.groups()
            print(f"      • {text:<44}{points:>7}")
        else:
            print(f"      • {reason}")


def run_profile(name: str, user_prefs: dict, songs: list, k: int) -> None:
    """Prints one profile and its top k recommendations, or the error it caused."""
    print_profile(name, user_prefs)
    try:
        recommendations = recommend_songs(user_prefs, songs, k=k)
    except ValueError as error:
        print(f"\n⚠️  Invalid profile: {error}")
        print("=" * WIDTH + "\n")
        return

    best = max_score(user_prefs)
    top_score = recommendations[0][1] if recommendations else 0.0
    if top_score < WEAK_MATCH_RATIO * best:
        print(f"\n⚠️  Weak match: the best song scores {top_score:.2f} of {best:.2f}.")
        print("    Nothing in the catalog fits this profile well; results are closest guesses.")
    print(f"\nTop {len(recommendations)} recommendations:")
    for rank, (song, score, explanation) in enumerate(recommendations, start=1):
        print_recommendation(rank, song, score, explanation, best)
    print("=" * WIDTH + "\n")


def describe_profile(profile: dict) -> str:
    """genre lofi · mood focused · energy 0.40 · acoustic yes · instrumental yes"""
    parts = [f"genre {profile['genre']}", f"mood {profile['mood']}", f"energy {profile['energy']:.2f}"]
    for key, label in (("likes_acoustic", "acoustic"), ("wants_instrumental", "instrumental")):
        if key in profile:
            parts.append(f"{label} {'yes' if profile[key] else 'no'}")
    return " · ".join(parts)


def print_agent_result(result: AgentResult, show_trace: bool) -> None:
    print("=" * WIDTH)
    print("🎵  MUSIC ASSISTANT".center(WIDTH))
    print("=" * WIDTH)
    print(textwrap.fill(f'Request: "{result.request}"', WIDTH, subsequent_indent="  "))
    print(f"Planner: {result.mode if result.mode != 'offline' else 'offline keyword planner (no AI)'}")
    print(f"Understood as: {describe_profile(result.profile)}")
    if result.rationale:
        print(textwrap.fill(f"Reasoning: {result.rationale}", WIDTH, subsequent_indent="  "))
    for note in result.notes:
        print(textwrap.fill(f"ℹ️  {note}", WIDTH, subsequent_indent="    "))
    print(f"Confidence: {result.confidence:.0%}  {score_bar(result.confidence, 1.0)}")

    best = max_score(result.profile)
    print(f"\nTop {len(result.recommendations)} recommendations:")
    for rank, (song, score, explanation) in enumerate(result.recommendations, start=1):
        print_recommendation(rank, song, score, explanation, best, result.explanations.get(song["id"], ""))
    print("-" * WIDTH)
    if result.summary:
        print(textwrap.fill(f"Summary: {result.summary}", WIDTH, subsequent_indent="  "))
    if result.issues:
        print("⚠️  Automatic checks:")
        for issue in result.issues:
            print(textwrap.fill(issue, WIDTH, initial_indent="   • ", subsequent_indent="     "))
    else:
        print("✅ Automatic checks: no problems found.")
    if result.trace_path:
        print(f"Trace saved to {os.path.relpath(result.trace_path)}")
    if show_trace:
        print("\nAgent steps:")
        for step in result.steps:
            detail = {k: v for k, v in step.items() if k not in ("step", "seconds")}
            print(f"  [{step['seconds']:>5.1f}s] {step['step']}: {json.dumps(detail, default=str)[:300]}")
    print("=" * WIDTH + "\n")


def build_agent(songs: list, args: argparse.Namespace) -> MusicAgent:
    """Creates the agent with the configured AI backend, offering setup when none exists."""
    client = None
    if not args.offline:
        try:
            client = client_from_env(args.provider, args.model)
        except ValueError as error:
            print(f"⚠️  {error}")
        configured_offline = os.environ.get("LLM_PROVIDER", "").strip().lower() == "offline"
        if client is None and not configured_offline and setup_llm.is_interactive():
            answer = input("No AI backend is set up yet. Set one up now? [Y/n] ").strip().lower()
            if answer not in ("n", "no"):
                setup_llm.run_wizard()
                client = client_from_env(args.provider, args.model)
        if client is not None:
            problem = setup_llm.prepare_client(client)
            if problem:
                print(f"⚠️  {client.name} isn't ready: {problem}.")
                print("    Continuing in offline mode. Run `python -m src.main --setup` to fix this.\n")
                client = None
    return MusicAgent(songs, llm=client, max_revisions=0 if args.no_self_check else 1)


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOG_DIR / "agent.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def parse_args() -> argparse.Namespace:
    all_names = [*PROFILES, *EDGE_CASE_PROFILES]
    parser = argparse.ArgumentParser(description="Run the music recommender.")
    parser.add_argument("--ask", metavar="REQUEST", help='plain-English request, e.g. "calm music for studying"')
    parser.add_argument("--setup", action="store_true", help="choose and configure an AI backend")
    parser.add_argument("--check", action="store_true", help="show whether the AI backend is ready")
    parser.add_argument("--offline", action="store_true", help="don't use an AI backend for --ask")
    parser.add_argument("--provider", choices=["gemini", "ollama", "llamacpp"], help="override LLM_PROVIDER")
    parser.add_argument("--model", help="override the model name")
    parser.add_argument("--trace", action="store_true", help="print every agent step after the results")
    parser.add_argument("--no-self-check", action="store_true", help="skip the AI critique/revision step")
    parser.add_argument("--profile", choices=all_names, help="run a single named profile")
    parser.add_argument("--edge-cases", action="store_true", help="run the adversarial profiles")
    parser.add_argument("-k", type=int, default=5, help="number of recommendations, 1-20 (default 5)")
    parser.add_argument("--catalog", type=Path, default=SONGS_CSV,
                        help="songs CSV (default data/songs.csv; data/songs_original.csv "
                             "reproduces the Module 3 results)")
    args = parser.parse_args()
    if not 1 <= args.k <= 20:
        parser.error("-k must be between 1 and 20")
    return args


def main() -> None:
    args = parse_args()
    if args.setup:
        setup_llm.run_wizard()
        return
    if args.check:
        print(setup_llm.report())
        return

    songs = load_songs(args.catalog)
    if args.ask is not None:
        setup_logging()
        agent = build_agent(songs, args)
        try:
            result = agent.run(args.ask, k=args.k)
        except ValueError as error:
            print(f"⚠️  {error}")
            raise SystemExit(2)
        print_agent_result(result, args.trace)
        return

    print(f"Loaded songs: {len(songs)}\n")

    if args.profile:
        profiles = {args.profile: {**PROFILES, **EDGE_CASE_PROFILES}[args.profile]}
    elif args.edge_cases:
        profiles = EDGE_CASE_PROFILES
    else:
        profiles = PROFILES

    for name, user_prefs in profiles.items():
        run_profile(name, user_prefs, songs, args.k)


if __name__ == "__main__":
    main()
