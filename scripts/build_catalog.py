"""
Builds data/songs.csv from the public Spotify Tracks Dataset.

Source: https://huggingface.co/datasets/maharshipandya/spotify-tracks-dataset
(114,000 tracks, BSD license; audio features collected from Spotify's Web API
before it was closed to new apps). Download dataset.csv, then run:

    python scripts/build_catalog.py path/to/dataset.csv

What it does:
1. Keeps the most popular tracks from 24 of the dataset's genre buckets, mapped
   to this project's genre labels (e.g. "study" -> "lofi", "heavy-metal" -> "metal").
2. Removes duplicates (the same song on several albums or in several buckets),
   spoken-word tracks, very short tracks and tracks with no detected tempo, and caps each genre at 3 songs
   per artist so one artist can't fill a genre.
3. Derives a mood label from Spotify's valence (positivity) and energy, using
   the rules in derive_mood(). Moods are NOT part of the source data.
4. Rewrites the "energy:" field and the "In this catalog:" paragraph of every
   section in data/knowledge/genres.md, so the notes the AI reads stay true.

All numbers (energy, valence, danceability, acousticness, instrumentalness,
tempo, popularity) are copied from the dataset unchanged.
"""

import argparse
import csv
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "songs.csv"
GENRE_NOTES = ROOT / "data" / "knowledge" / "genres.md"

# (dataset bucket, project label, buckets whose artists are excluded).
# Order matters: a song found in several buckets keeps the first genre listed,
# so specific genres come before broad ones ("September" is disco, not jazz).
GENRES = [
    ("study", "lofi", ()),
    ("classical", "classical", ()),
    ("ambient", "ambient", ()),
    ("heavy-metal", "metal", ()),        # the "metal" bucket is mostly mainstream rock
    ("bluegrass", "bluegrass", ()),
    ("k-pop", "k-pop", ()),
    ("latin", "latin", ()),
    ("reggae", "reggae", ("latin", "latino", "reggaeton")),  # the bucket is full of reggaeton
    ("disco", "disco", ()),
    ("edm", "edm", ()),
    ("synth-pop", "synth-pop", ()),
    ("trip-hop", "trip hop", ()),
    ("punk", "punk", ()),
    ("pop", "pop", ()),
    ("indie-pop", "indie pop", ()),
    ("rock", "rock", ()),
    ("hip-hop", "hip hop", ()),
    ("funk", "funk", ()),
    ("soul", "soul", ()),
    ("r-n-b", "r&b", ()),
    ("blues", "blues", ()),
    ("country", "country", ()),
    ("folk", "folk", ()),
    ("jazz", "jazz", ()),
]

ELECTRONIC = {"edm", "disco", "k-pop", "pop", "synth-pop", "latin"}
HEAVY = {"metal", "punk", "rock"}
WARM = {"r&b", "soul"}
ROOTS = {"country", "folk", "bluegrass", "blues"}
CALM_INSTRUMENTAL = {"lofi", "classical"}
DREAMY = {"ambient", "trip hop"}

COLUMNS = ["id", "title", "artist", "genre", "mood", "energy", "tempo_bpm", "valence",
           "danceability", "acousticness", "instrumentalness", "popularity", "explicit", "album", "spotify_id"]


def derive_mood(energy: float, valence: float, danceability: float, acousticness: float,
                instrumentalness: float, speechiness: float, genre: str) -> str:
    """Maps Spotify's energy (arousal) and valence (positivity) to one of the 16 moods.

    Based on the valence-arousal model of emotion: high energy + high valence is
    happy/euphoric, high energy + low valence is intense/angry, low energy + low
    valence is sad, and so on. Genre and other features break ties.
    """
    if energy >= 0.75:
        if valence >= 0.65:
            return "euphoric" if genre in ELECTRONIC and danceability >= 0.65 else "happy"
        if valence >= 0.40:
            return "confident" if genre == "hip hop" or speechiness >= 0.15 else "energetic"
        return "angry" if genre in HEAVY and energy >= 0.85 else "intense"
    if energy >= 0.45:
        if valence >= 0.70:
            return "happy"
        if valence >= 0.50:
            if genre in WARM and speechiness < 0.15:  # rap filed under R&B isn't a love song
                return "romantic"
            return "confident" if genre == "hip hop" or speechiness >= 0.15 else "uplifting"
        if valence >= 0.30:
            return "nostalgic" if genre in ROOTS else "moody"
        return "melancholy"
    if instrumentalness >= 0.5:
        if valence < 0.25:
            return "melancholy"
        if genre in CALM_INSTRUMENTAL:
            return "focused"
        if genre in DREAMY:
            return "dreamy"
        return "relaxed" if valence >= 0.5 else "chill"
    if valence >= 0.55:
        return "relaxed" if acousticness >= 0.5 else "chill"
    if genre in WARM and valence >= 0.25 and speechiness < 0.15:  # slow soul/R&B ballads are mostly love songs
        return "romantic"
    if valence >= 0.35:
        return "chill"
    return "sad"


def clean_title(title: str) -> str:
    """Drops remaster tags: "Hotel California - 2013 Remaster" -> "Hotel California"."""
    return re.sub(r"\s+-\s+(\d{4}\s+)?(Digital\s+)?Remaster(ed)?(\s+\d{4})?(\s+Version)?$", "",
                  title.strip(), flags=re.I)


def song_key(title: str, artist: str) -> tuple:
    return (re.sub(r"[^a-z0-9]+", "", title.lower()), artist.split(",")[0].strip().lower())


def build(dataset: Path, per_genre: int, artist_cap: int) -> list:
    rows = list(csv.DictReader(open(dataset, newline="", encoding="utf-8")))
    by_bucket = defaultdict(list)
    for row in rows:
        by_bucket[row["track_genre"]].append(row)

    seen, catalog = set(), []
    for bucket, label, excluded_buckets in GENRES:
        excluded_artists = {r["artists"].split(";")[0] for b in excluded_buckets for r in by_bucket[b]}
        per_artist = Counter()
        picked = 0
        for row in sorted(by_bucket[bucket], key=lambda r: -int(r["popularity"])):
            if picked == per_genre:
                break
            artist = row["artists"].replace(";", ", ")
            first_artist = artist.split(",")[0]
            if (int(row["popularity"]) == 0 or float(row["speechiness"]) > 0.66
                    or int(row["duration_ms"]) < 60_000 or not row["track_name"].strip()
                    or float(row["tempo"]) == 0  # Spotify reports 0 when it found no beat
                    or first_artist in excluded_artists or per_artist[first_artist] >= artist_cap):
                continue
            title = clean_title(row["track_name"])
            key = song_key(title, artist)
            if key in seen:
                continue
            seen.add(key)
            per_artist[first_artist] += 1
            picked += 1
            values = {f: float(row[f]) for f in ("energy", "valence", "danceability", "acousticness",
                                                 "instrumentalness", "speechiness", "tempo")}
            catalog.append({
                "title": title,
                "artist": artist,
                "genre": label,
                "mood": derive_mood(values["energy"], values["valence"], values["danceability"],
                                    values["acousticness"], values["instrumentalness"],
                                    values["speechiness"], label),
                "energy": round(values["energy"], 3),
                "tempo_bpm": round(values["tempo"], 1),
                "valence": round(values["valence"], 3),
                "danceability": round(values["danceability"], 3),
                "acousticness": round(values["acousticness"], 3),
                "instrumentalness": round(values["instrumentalness"], 3),
                "popularity": int(row["popularity"]),
                "album": row["album_name"].strip(),
                "explicit": row["explicit"] == "True",
                "spotify_id": row["track_id"],
            })
    for number, song in enumerate(catalog, start=1):
        song["id"] = number
    return catalog


def write_catalog(catalog: list) -> None:
    with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(catalog)


def catalog_paragraph(songs: list, bucket: str) -> str:
    energies = sorted(s["energy"] for s in songs)
    instrumental = sum(s["instrumentalness"] >= 0.5 for s in songs) / len(songs)
    acoustic = sum(s["acousticness"] >= 0.5 for s in songs) / len(songs)
    moods = ", ".join(m for m, _ in Counter(s["mood"] for s in songs).most_common(3))
    top = sorted(songs, key=lambda s: -s["popularity"])[:3]
    examples = ", ".join(f'"{s["title"]}" by {s["artist"].split(",")[0]}' for s in top)
    return (f"In this catalog: {len(songs)} songs from Spotify's \"{bucket}\" genre, energy "
            f"{energies[0]:.2f}-{energies[-1]:.2f} (median {statistics.median(energies):.2f}), "
            f"{instrumental:.0%} instrumental, {acoustic:.0%} acoustic. Most common moods: {moods}. "
            f"Most popular: {examples}.")


def update_genre_notes(catalog: list) -> None:
    """Rewrites each section's energy range and "In this catalog:" paragraph from the data."""
    text = GENRE_NOTES.read_text(encoding="utf-8")
    by_genre = defaultdict(list)
    for song in catalog:
        by_genre[song["genre"]].append(song)
    for bucket, label, _ in GENRES:
        songs = by_genre[label]
        match = re.search(rf"^## {re.escape(label)}\n(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
        if not match:
            raise SystemExit(f"data/knowledge/genres.md has no section for genre {label!r}")
        section = match.group(0)
        energies = sorted(s["energy"] for s in songs)
        low, high = energies[len(energies) // 10], energies[len(energies) * 9 // 10]
        new = re.sub(r"^energy: .*$", f"energy: {low:.2f}-{high:.2f}", section, flags=re.M)
        new = re.sub(r"^In this catalog:.*$", catalog_paragraph(songs, bucket), new, flags=re.M)
        text = text.replace(section, new)
    GENRE_NOTES.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("dataset", type=Path, help="path to the dataset's dataset.csv")
    parser.add_argument("--per-genre", type=int, default=50, help="songs per genre (default 50)")
    parser.add_argument("--artist-cap", type=int, default=3, help="max songs per artist per genre (default 3)")
    args = parser.parse_args()

    catalog = build(args.dataset, args.per_genre, args.artist_cap)
    write_catalog(catalog)
    update_genre_notes(catalog)
    genres = Counter(s["genre"] for s in catalog)
    moods = Counter(s["mood"] for s in catalog)
    print(f"Wrote {len(catalog)} songs to {OUTPUT.relative_to(ROOT)}")
    print("Genres:", ", ".join(f"{g} {n}" for g, n in genres.items()))
    print("Moods: ", ", ".join(f"{m} {n}" for m, n in moods.most_common()))


if __name__ == "__main__":
    main()
