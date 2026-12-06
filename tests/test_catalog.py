"""Checks on the real-song catalog and the rules used to build it."""

import importlib.util
from collections import Counter
from pathlib import Path

import pytest

from src.recommender import load_songs

ROOT = Path(__file__).resolve().parent.parent
SONGS = load_songs(str(ROOT / "data" / "songs.csv"))

spec = importlib.util.spec_from_file_location("build_catalog", ROOT / "scripts" / "build_catalog.py")
build_catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_catalog)


def test_catalog_has_50_songs_in_each_of_24_genres():
    counts = Counter(song["genre"] for song in SONGS)
    assert len(SONGS) == 1200 and len(counts) == 24 and set(counts.values()) == {50}


def test_catalog_values_are_in_range_and_songs_are_unique():
    for song in SONGS:
        for field in ("energy", "valence", "danceability", "acousticness", "instrumentalness"):
            assert 0.0 <= song[field] <= 1.0, (song["title"], field)
        assert 0 < song["popularity"] <= 100 and song["tempo_bpm"] > 0
        assert len(song["spotify_id"]) == 22
    keys = [build_catalog.song_key(song["title"], song["artist"]) for song in SONGS]
    assert len(keys) == len(set(keys))


def test_no_artist_has_more_than_three_songs_in_a_genre():
    per_artist = Counter((song["genre"], song["artist"].split(",")[0]) for song in SONGS)
    assert max(per_artist.values()) <= 3


def test_every_catalog_mood_has_a_knowledge_section():
    from src.knowledge import KnowledgeBase
    assert {song["mood"] for song in SONGS} <= set(KnowledgeBase.from_dir().titles("moods"))


@pytest.mark.parametrize("features, genre, expected", [
    ((0.90, 0.85, 0.80, 0.10, 0.0, 0.05), "pop", "euphoric"),     # loud, positive, danceable
    ((0.95, 0.20, 0.40, 0.01, 0.0, 0.08), "metal", "angry"),      # loud and negative
    ((0.20, 0.10, 0.30, 0.90, 0.0, 0.04), "folk", "sad"),         # quiet, negative, vocals
    ((0.30, 0.40, 0.60, 0.70, 0.90, 0.04), "lofi", "focused"),    # quiet instrumental study beat
    ((0.30, 0.30, 0.50, 0.60, 0.0, 0.04), "soul", "romantic"),    # slow soul ballad
])
def test_derive_mood_follows_valence_and_energy(features, genre, expected):
    assert build_catalog.derive_mood(*features, genre) == expected


def test_clean_title_drops_remaster_tags_only():
    assert build_catalog.clean_title("Hotel California - 2013 Remaster") == "Hotel California"
    assert build_catalog.clean_title("Free Bird - Remastered 2018") == "Free Bird"
    assert build_catalog.clean_title("Six Days - Remix") == "Six Days - Remix"
