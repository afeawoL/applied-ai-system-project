# 🎧 VibeMatch AI: a music assistant that checks its own work

Tell VibeMatch what you want to hear in plain English, like *"something to get me through a late night coding session, nothing with lyrics"*, and it recommends songs from a catalog of **1,200 real Spotify tracks** and explains every pick. Behind that one sentence, an AI agent looks up notes about genres, moods and listening situations, turns your words into a taste profile, ranks songs with a transparent scoring formula, reviews its own results, and explains them using only facts it can point to.

**Why it matters:** language models are good at understanding what people mean but bad at being trustworthy decision-makers: they can invent labels, ignore constraints or state guesses with confidence. VibeMatch uses the model only where it is strong (reading the request, judging fit, writing explanations) and keeps the ranking in deterministic, tested code. Every AI output is validated before it is used, every step is logged, and if the AI fails or isn't configured the system keeps working in an offline mode and says so.

---

## The original project: Music Recommender Simulation (Module 3)

This project extends my **Music Recommender Simulation** from Module 3 (*VibeMatch 1.0*). That system was a content-based recommender: it scored a 20-song catalog against a structured taste profile (favorite genre, mood, target energy, and optional acoustic and instrumental preferences) and returned the top 5 songs, each with a point-by-point explanation such as *"genre match: lofi (+2.00)"*. It worked well, but only for someone who could fill in an exact profile, and it could not tell when its own results missed the point. Its full documentation, five experiments and sample outputs are in [docs/original_project.md](docs/original_project.md).

### What's new in the final version

| Feature | What it does | Where |
| --- | --- | --- |
| **Plain-English requests** | `--ask "..."` instead of hand-written profiles | [src/main.py](src/main.py) |
| **Agentic workflow** | Plans a profile, checks it, recommends, critiques its own results and may revise once, then explains | [src/agent.py](src/agent.py) |
| **Retrieval (RAG)** | Looks up notes from a hand-written knowledge base (24 genres, 16 moods, 15 listening situations) and uses them to plan and to ground explanations | [src/knowledge.py](src/knowledge.py), [data/knowledge/](data/knowledge/) |
| **Guardrails** | Validates the request, the AI's profile, the results and the AI's explanations | [src/guardrails.py](src/guardrails.py) |
| **Choice of AI backend** | Gemini, or a local model through Ollama or llama.cpp, or no AI at all | [src/llm.py](src/llm.py) |
| **Setup wizard** | Detects what's installed, saves settings, starts Ollama, offers model downloads | [src/setup_llm.py](src/setup_llm.py) |
| **Logging** | Every agent step is saved as a JSON trace in `logs/` | [src/agent.py](src/agent.py) |
| **Real catalog** | 1,200 real songs (24 genres × 50) with Spotify's audio features, replacing the 20 made-up songs | [scripts/build_catalog.py](scripts/build_catalog.py), [data/songs.csv](data/songs.csv) |
| **Evaluation harness** | 14 fixed requests with pass/fail criteria, run against offline mode, Gemini and a local model | [src/evaluate.py](src/evaluate.py), [docs/evaluation/](docs/evaluation/) |

---

## Architecture overview

Source: [diagrams/architecture.mmd](diagrams/architecture.mmd) (GitHub renders the copy below).

```mermaid
flowchart TD
    %% System architecture: AI music assistant (python -m src.main --ask "...")
    %% Solid arrows = main data flow. Dotted arrows = fallbacks, configuration, logging and testing.
    user(["👤 Listener<br/>plain-English request<br/>e.g. 'calm music for studying, no vocals'"])

    subgraph config["Setup - src/setup_llm.py"]
        setup["--setup wizard / --check<br/>pick Gemini, Ollama, llama.cpp or offline<br/>starts Ollama, offers model download"]
        env[(".env (git-ignored)<br/>provider, model, API key")]
    end

    subgraph agent["MusicAgent.run() - src/agent.py"]
        guardIn["1. Guard input<br/>guardrails.check_request<br/>rejects empty text, trims long text"]
        retrieve["2. Retrieve notes<br/>knowledge.py BM25 search"]
        plan["3. Plan a taste profile<br/>LLM with JSON schema + few-shot examples<br/>genre, mood, energy, acoustic, instrumental"]
        offline["Offline planner<br/>alias matches in the knowledge base"]
        validate{"4. Validate profile<br/>guardrails.check_profile<br/>labels in catalog, energy 0-1"}
        recommend["5. Recommend<br/>recommender.recommend_songs<br/>deterministic scoring, top k"]
        checks["6. Rule checks<br/>guardrails.check_results<br/>weak match, vocals, energy gap, acoustic"]
        critique{"7. Self-critique<br/>LLM reviews the list"}
        revise["Revise profile<br/>kept only if rule checks don't get worse<br/>and stated preferences are unchanged"]
        explain["8. Explain picks<br/>LLM grounded in score reasons + notes"]
        checkExp{"Explanation guardrail<br/>guardrails.check_explanations<br/>one per song, no unknown citations"}
        fallbackExp["Rule-based explanations"]
    end

    kb[("data/knowledge/<br/>genres.md · moods.md · activities.md")]
    subgraph dataPrep["Data preparation - scripts/build_catalog.py"]
        spotify[("Spotify Tracks Dataset<br/>114,000 tracks with audio features")]
        build["build_catalog.py<br/>top 50 per genre x 24 genres, deduplicated,<br/>moods derived from valence + energy"]
    end
    songs[("data/songs.csv<br/>1,200 real songs")]
    llm["LLM backend - src/llm.py<br/>Gemini API or local Ollama / llama.cpp<br/>retries, errors raised as LLMError"]
    output(["Terminal output - src/main.py<br/>interpreted profile, top k with explanations,<br/>confidence, catalog notes, check warnings"])
    trace[("logs/trace-*.json + logs/agent.log<br/>every step, prompt result and decision")]

    subgraph humans["Human and automated checking"]
        review["👤 Listener / developer<br/>reads explanations, warnings<br/>and saved traces"]
        pytest["pytest: 41 tests<br/>scoring, catalog, guardrails, fallbacks<br/>fake LLM with scripted bad answers"]
        evaluator["src/evaluate.py<br/>14 fixed requests with pass/fail criteria<br/>offline vs Gemini vs local model"]
        results[("docs/evaluation/<br/>results tables + JSON")]
    end

    %% Main flow
    user --> guardIn --> retrieve --> plan --> validate
    kb --> retrieve
    validate -- "valid" --> recommend
    validate -- "invalid: error sent back to the LLM (max 2 repairs)" --> plan
    songs --> recommend
    recommend --> checks --> critique
    critique -- "satisfied" --> explain
    critique -- "not satisfied + revised profile" --> revise
    revise -- "re-rank (max 1 round)" --> recommend
    explain --> checkExp
    checkExp -- "passes" --> output
    checkExp -- "fails" --> fallbackExp --> output
    output --> review

    %% LLM calls
    plan <-.-> llm
    critique <-.-> llm
    explain <-.-> llm

    %% Fallbacks when no LLM is configured or it fails
    plan -. "LLM unavailable or repairs used up" .-> offline
    kb -.-> offline
    offline --> validate
    checks -. "offline mode: no critique" .-> explain
    explain -. "offline mode" .-> fallbackExp

    %% Configuration, logging and testing
    setup --> env
    env -. "configures" .-> llm
    agent -. "every step logged" .-> trace
    trace --> review
    pytest -. "tests scoring and validation" .-> recommend
    pytest -. "tests guardrails, repairs and fallbacks" .-> agent
    evaluator -. "runs requests through" .-> agent
    evaluator --> results --> review

    %% Data preparation
    spotify --> build --> songs
    build -. "rewrites catalog facts" .-> kb
```

**How a request flows through the system:**

1. **Guard input:** empty or symbol-only requests are rejected; very long ones are shortened.
2. **Retrieve:** a BM25 keyword search picks the 5 most relevant notes from the knowledge base (for example `activities:coding` and `genres:lofi` for a coding request).
3. **Plan:** the LLM reads the request and the notes and returns a taste profile as JSON. A schema limits genre and mood to labels that actually exist in the catalog (or `any`).
4. **Validate and repair:** the profile is checked (labels, types, energy between 0 and 1). If it fails, the error is sent back to the LLM to fix, up to 2 times; after that, or if the LLM can't be reached, the **offline planner** builds the profile from alias matches in the knowledge base.
5. **Recommend:** the original scoring formula ranks all 1,200 songs. The AI never sets scores.
6. **Rule checks:** code checks the list against the profile: weak overall match, songs with vocals when you asked for none, energy far from the target, wrong sound.
7. **Self-critique:** the LLM reviews the list. If it finds a real problem it proposes a revised profile, which is accepted only if it keeps every preference you stated and doesn't make the rule checks worse.
8. **Explain:** the LLM explains each pick using the score breakdown and the retrieved notes, citing them like `[genres:lofi]`. A guardrail requires one explanation per song and strips citations of notes that were never retrieved; if the output is malformed, rule-based explanations are shown instead.

**Where humans and tests check the AI:** the output shows how the request was understood, a confidence score, any catalog limitations and every failed check, so the listener can judge the result. The full trace of every step is saved to `logs/` for the developer, 41 automated tests check the scoring, the catalog, the guardrails and every fallback path, and an evaluation script scores the whole system on 14 fixed requests (see [Testing and evaluation](#testing-and-evaluation)).

---

## Setup

You need **Python 3.9 or newer**. The app uses only the standard library; `pytest` is needed for the tests.

1. **Get the code**

   ```bash
   git clone https://github.com/afeawoL/applied-ai-system-project.git
   cd applied-ai-system-project
   ```

2. **Create a virtual environment and install the test dependency** (optional but recommended)

   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. **Choose an AI backend.** Run the setup wizard and follow the prompts:

   ```bash
   python -m src.main --setup
   ```

   | Option | What you need | Notes |
   | --- | --- | --- |
   | 1. Gemini | A free API key from [Google AI Studio](https://aistudio.google.com/apikey) | The wizard checks the key before saving it |
   | 2. Ollama | [Ollama](https://ollama.com/download) installed | The wizard starts the server and offers to download a model (`qwen2.5:7b` recommended, about 4.7 GB) |
   | 3. llama.cpp | A running `llama-server` | Enter its URL |
   | 4. No AI | Nothing | Offline keyword mode |

   Settings are saved to `.env`, which git ignores. You can also copy [.env.example](.env.example) to `.env` and edit it. If you skip this step, the first `--ask` offers to run the wizard.

4. **Check that the backend is ready**

   ```bash
   python -m src.main --check
   ```

5. **Ask for music**

   ```bash
   python -m src.main --ask "calm music for studying, no vocals"
   python -m src.main --ask "songs for the gym" -k 3 --trace    # top 3, print every agent step
   python -m src.main --ask "songs for the gym" --offline       # no AI, keyword planner only
   ```

6. **Run the tests and the evaluation**

   ```bash
   python -m pytest                      # 41 unit tests, no network needed
   python -m src.evaluate --mode offline # 14 requests, pass/fail summary, a second
   python -m src.evaluate                # offline + your configured AI backend
   ```

7. **Optional: rebuild the catalog** from the [Spotify Tracks Dataset](https://huggingface.co/datasets/maharshipandya/spotify-tracks-dataset) (download its `dataset.csv`, 20 MB):

   ```bash
   python scripts/build_catalog.py path/to/dataset.csv
   ```

**All options:** `--ask TEXT`, `--setup`, `--check`, `--offline`, `--provider gemini|ollama|llamacpp`, `--model NAME`, `--trace`, `--no-self-check`, `-k 1-20`. `--catalog PATH` picks a different songs file. The original profile modes still work: `python -m src.main` (four standard profiles), `--profile NAME` and `--edge-cases`; add `--catalog data/songs_original.csv` to reproduce the Module 3 outputs exactly.

---

## Sample interactions

These are unedited runs on the real catalog with the local model `qwen2.5:7b` (Ollama, on an M4 Pro Mac) and `-k 3` to keep them short. Each took 31–49 seconds; the full step-by-step traces were saved to `logs/`. Earlier runs with Gemini behaved the same way but took 2–3 minutes each.

### 1. A situation, not a genre: "late night coding, nothing with lyrics"

The request names no genre or mood. Retrieval found the `activities:coding` note, and the planner turned "nothing with lyrics" into `instrumental yes`. The result is three instrumental lofi tracks with focused moods, and no rule check failed.

```text
$ python -m src.main --ask "I need something to get me through a late night coding session, nothing with lyrics" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "I need something to get me through a late night coding
  session, nothing with lyrics"
Planner: ollama (qwen2.5:7b)
Understood as: genre lofi · mood focused · energy 0.45 · instrumental yes
Reasoning: Late-night coding sessions require instrumental music
  with a steady beat to keep the programmer focused. The request
  specifies no lyrics, which aligns with the instrumental
  preference.
Confidence: 99%  ████████████████████

Top 3 recommendations:
----------------------------------------------------------------
#1  Ditty  ·  Dusty Decks
    lofi / focused
    Score 6.16 / 6.25  ████████████████████
    💬 'Ditty' by Dusty Decks is a great choice with its low
       energy and instrumental nature, making it perfect for
       coding sessions.
    Why:
      • genre match: lofi                             +2.00
      • mood match: focused                           +1.00
      • energy 0.45 vs. your target 0.45              +2.49
      • instrumental, instrumentalness 0.89           +0.67
----------------------------------------------------------------
#2  Distractions  ·  Timothy Infinite
    lofi / focused
    Score 6.07 / 6.25  ███████████████████░
    💬 'Distractions' by Timothy Infinite has a similar vibe,
       with its steady, instrumental beat that won't pull your
       focus away.
    Why:
      • genre match: lofi                             +2.00
      • mood match: focused                           +1.00
      • energy 0.41 vs. your target 0.45              +2.40
      • instrumental, instrumentalness 0.90           +0.67
----------------------------------------------------------------
#3  Eskgrow  ·  Moon Ladder
    lofi / focused
    Score 6.06 / 6.25  ███████████████████░
    💬 'Eskgrow' by Moon Ladder rounds out the list with its
       instrumental lofi beats that are ideal for coding late
       into the night.
    Why:
      • genre match: lofi                             +2.00
      • mood match: focused                           +1.00
      • energy 0.39 vs. your target 0.45              +2.35
      • instrumental, instrumentalness 0.94           +0.71
----------------------------------------------------------------
Summary: These lofi tracks are perfect for your late-night
  coding session. 'Ditty' by Dusty Decks and 'Distractions' by
  Timothy Infinite offer focused, instrumental beats that keep
  the energy low and steady, ideal for concentration. 'Eskgrow'
  by Moon Ladder also fits the bill, providing a calm,
  instrumental background. All three songs are great for
  maintaining focus without any distracting lyrics.
✅ Automatic checks: no problems found.
Trace saved to logs/trace-20261206-132137-766382.json
================================================================
```

### 2. Something the catalog doesn't have: "polka for my grandma's birthday party"

The planner says up front that there is no polka and asks for happy, high-energy music. This run is the first time the **self-critique rejected a list live**, and the saved trace shows it did so for a wrong reason. It complained that "the recommended songs are punk", but the first list was Belinda Carlisle, Jimmy Eat World and Cage the Elephant. Its revision only *added* two preferences the listener never stated: not acoustic, and with vocals. The acceptance rules allowed this, because they stop a revision from dropping or changing stated preferences but not from adding new ones. The final list is still sensible party music, and the explanations say plainly that none of it is polka. This loophole is listed under future work in the [model card](model_card.md).

```text
$ python -m src.main --ask "polka music for my grandma's birthday party" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "polka music for my grandma's birthday party"
Planner: ollama (qwen2.5:7b)
Understood as: genre any · mood happy · energy 0.85 · acoustic no · instrumental no
Reasoning: A birthday party is a celebration, so it should be
  upbeat and happy. Polka music is a specific genre that fits
  well with the festive atmosphere, though it's not directly
  listed in the allowed genres, it is related to the allowed
  'dance' category which is not explicitly mentioned but can be
  inferred as upbeat and energetic. Given the context, we can
  use 'upbeat' as the mood. Since it's for a birthday party, the
  energy level should be high, around 0.85. Acoustic preferences
  are not mentioned, so we keep it as null.
ℹ️  The catalog lacks direct polka music, but we can use related
    upbeat dance music as a substitute.
ℹ️  The AI self-check revised the profile: The recommended songs
    are punk, which is not a polka genre.
Confidence: 100%  ████████████████████

Top 3 recommendations:
----------------------------------------------------------------
#1  This Charming Man  ·  The Smiths
    punk / happy
    Score 4.74 / 4.75  ████████████████████
    💬 This song by The Smiths is happy and energetic, with a
       produced sound, fitting the mood and energy you're
       looking for, but it's not polka.
    Why:
      • mood match: happy                             +1.00
      • energy 0.85 vs. your target 0.85              +2.49
      • produced (non-acoustic) sound, acousticness 0.01  +0.50
      • vocals, instrumentalness 0.00                 +0.75
----------------------------------------------------------------
#2  Heaven Is a Place On Earth  ·  Belinda Carlisle
    synth-pop / happy
    Score 4.73 / 4.75  ████████████████████
    💬 Belinda Carlisle's 'Heaven Is a Place On Earth' is also
       happy and energetic, with a produced sound, matching the
       mood and energy well, but it's not polka either.
    Why:
      • mood match: happy                             +1.00
      • energy 0.85 vs. your target 0.85              +2.50
      • produced (non-acoustic) sound, acousticness 0.02  +0.49
      • vocals, instrumentalness 0.00                 +0.75
----------------------------------------------------------------
#3  Missing - Todd Terry Remix / Radio Edit  ·  Everything But The Girl
    trip hop / happy
    Score 4.73 / 4.75  ████████████████████
    💬 The Todd Terry Remix of 'Missing' by Everything But The
       Girl is happy and energetic, with a produced sound,
       fitting the mood and energy, but it's not polka.
    Why:
      • mood match: happy                             +1.00
      • energy 0.85 vs. your target 0.85              +2.49
      • produced (non-acoustic) sound, acousticness 0.02  +0.49
      • vocals, instrumentalness 0.00                 +0.75
----------------------------------------------------------------
Summary: Unfortunately, none of the songs in this catalog match
  the request for polka music. The closest matches are upbeat
  and happy, but they fall short of the traditional polka sound.
  For a polka-themed party, you might want to look for specific
  polka artists or albums.
✅ Automatic checks: no problems found.
Trace saved to logs/trace-20261206-132155-733635.json
================================================================
```

### 3. Emotional, indirect language: "something to wallow in after a breakup"

The planner combined the breakup situation (sad, slow) with "it's raining" and inferred an acoustic preference the listener never stated. The picks are real sad songs (Billie Eilish, Duke Ellington and John Coltrane, Novo Amor). This run also shows a **limitation**: the summary claims all three songs are "in the ambient genre", which is wrong (they are pop, jazz and ambient). The explanation guardrail checks structure and citations but not facts in the summary; see the [model card](model_card.md).

```text
$ python -m src.main --ask "something to wallow in after a breakup, it's raining and I just want to feel sad" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "something to wallow in after a breakup, it's raining
  and I just want to feel sad"
Planner: ollama (qwen2.5:7b)
Understood as: genre any · mood sad · energy 0.30 · acoustic yes
Reasoning: The listener is feeling sad after a breakup and wants
  music that matches their current emotional state. The rainy
  weather suggests a melancholy mood, and the request to
  'wallow' indicates a desire for slow, quiet, and acoustic
  music.
Confidence: 99%  ████████████████████

Top 3 recommendations:
----------------------------------------------------------------
#1  lovely (with Khalid)  ·  Billie Eilish, Khalid
    pop / sad
    Score 3.96 / 4.00  ████████████████████
    💬 This pop song by Billie Eilish and Khalid has a sad mood,
       low energy, and an acoustic sound, making it a perfect
       choice for feeling down after a breakup.
    Why:
      • mood match: sad                               +1.00
      • energy 0.30 vs. your target 0.30              +2.49
      • acoustic sound, acousticness 0.93             +0.47
----------------------------------------------------------------
#2  In A Sentimental Mood  ·  Duke Ellington, John Coltrane
    jazz / sad
    Score 3.96 / 4.00  ████████████████████
    💬 'In A Sentimental Mood' by Duke Ellington and John
       Coltrane is a jazz song that fits the profile with its
       sad mood, low energy, and acoustic nature.
    Why:
      • mood match: sad                               +1.00
      • energy 0.30 vs. your target 0.30              +2.49
      • acoustic sound, acousticness 0.94             +0.47
----------------------------------------------------------------
#3  State Lines  ·  Novo Amor
    ambient / sad
    Score 3.95 / 4.00  ████████████████████
    💬 Novo Amor's 'State Lines' is an ambient song that matches
       the requested mood and energy level, with its acoustic
       sound and slightly lower energy.
    Why:
      • mood match: sad                               +1.00
      • energy 0.31 vs. your target 0.30              +2.48
      • acoustic sound, acousticness 0.96             +0.48
----------------------------------------------------------------
Summary: All three songs are perfect for wallowing in sadness
  after a breakup, with their slow, acoustic, and melancholic
  qualities. 'lovely (with Khalid)' by Billie Eilish and Khalid,
  'In A Sentimental Mood' by Duke Ellington and John Coltrane,
  and 'State Lines' by Novo Amor are all in the ambient genre,
  which is great for feeling down on a rainy day.
✅ Automatic checks: no problems found.
Trace saved to logs/trace-20261206-132146-535233.json
================================================================
```

### 4. A rejected request

The input guardrail stops requests that contain no words before anything else runs (exit code 2):

```text
$ python -m src.main --ask "???"
⚠️  please describe the music you want, e.g. 'calm music for studying'
```

For a side-by-side comparison of offline mode, Gemini and the local model on 14 requests, see [Testing and evaluation](#testing-and-evaluation).

---

## Design decisions

**The AI chooses the profile; it never chooses the ranking.** The scoring formula from Module 3 is transparent, tested and documented in five experiments. Letting the LLM rank songs directly would have been simpler, but it would make every result unexplainable and untestable. The trade-off: the system can only be as good as the formula, so a request the five scoring features can't express (lyrics, language, a specific artist) can only be approximated, and the planner is told to say so.

**Constrain first, then validate.** In the first live test, before any constraints, Gemini answered a study request with `"genre": "Lo-Fi", "mood": "Calm"`, and "Calm" isn't a mood in the catalog. Now a JSON schema limits genre and mood to catalog labels, and a validator still checks everything, because local models and other providers don't all enforce schemas strictly. Validation errors go back to the model to fix rather than being silently patched, so the trace shows exactly what went wrong.

**A small hand-written knowledge base with keyword search, not embeddings.** Fifty-five short sections are enough to describe this catalog, and BM25 needs no extra libraries or model downloads. Each note also states what the catalog actually contains ("only one rock song"), which lets explanations be honest about gaps. The trade-off is that keyword search misses paraphrases; the LLM covers most of that, and the offline planner relies on a list of aliases.

**Self-critique with objective acceptance rules.** An LLM reviewing its own work can talk itself into a worse answer. A revision is accepted only if it keeps every preference the listener stated and doesn't increase the number of rule-check failures, and there is at most one revision round, to limit cost and latency.

**Always have a fallback.** Every LLM call can fail (rate limits, timeouts, no key), so every step has a deterministic fallback: offline planner, no critique, rule-based explanations. The output always says which planner produced the profile and why it fell back. This also makes the project reproducible for anyone without an API key.

**Standard library only, with a choice of backend.** No SDKs means nothing to install and nothing to break. The client speaks Gemini's API and the OpenAI-style API that Ollama, llama.cpp and LM Studio all provide, so the same code can run fully locally for privacy and zero cost. The trade-off: local models follow the format less reliably, and the free Gemini tier is slow (25–85 seconds per call during testing, three calls per request; `qwen2.5:7b` on an M4 Pro Mac took 5–25 seconds per call).

---

## Testing and evaluation

<!-- TESTING -->

---

## Data and credits

- **Songs:** 1,200 real tracks selected from the [Spotify Tracks Dataset](https://huggingface.co/datasets/maharshipandya/spotify-tracks-dataset) by Maharshi Pandya on Hugging Face (BSD license), which collected audio features through Spotify's Web API. Titles, artists, albums, Spotify IDs and every number (energy, valence, danceability, acousticness, instrumentalness, tempo, popularity, explicit) are copied unchanged. Popularity is a 2022 snapshot.
- **Genres** are the dataset's search buckets mapped to this project's labels (for example `study` → `lofi`, `heavy-metal` → `metal`); see [scripts/build_catalog.py](scripts/build_catalog.py) for the mapping and the clean-up rules.
- **Moods are derived, not real data:** a rule maps each song's valence and energy to one of 16 moods. They are approximations; see the [model card](model_card.md).
- **Knowledge notes** in [data/knowledge/](data/knowledge/) are hand-written, except each genre's "In this catalog" line, which the build script generates from the data.
- The original 20 made-up songs from Module 3 are kept in [data/songs_original.csv](data/songs_original.csv).

---

## Reflection

This project changed how I think about building with AI. The model turned out to be the easy part: one well-written prompt gets it to read a request correctly most of the time. Most of the work was everything around it: deciding what the model is allowed to decide, checking every answer before using it, and planning for the call that times out or returns a label that doesn't exist. Testing with a fake model that returns scripted bad answers was the most useful habit I picked up, because it let me prove each guardrail works without waiting on a real API. The broader lesson for problem-solving: break the task into steps, give each step to whatever does it most reliably (language to the model, arithmetic and rules to code), and make every decision visible.

My full reflection on working with AI tools, including suggestions I accepted and rejected, and the system's limitations, is in the [model card](model_card.md).

---

## Project structure

```text
├── src/
│   ├── main.py          # command-line interface (--ask, --setup, --check, profile modes)
│   ├── agent.py         # the agent loop, prompts, offline planner, traces
│   ├── knowledge.py     # knowledge base parsing and BM25 retrieval
│   ├── guardrails.py    # input, profile, result and explanation checks
│   ├── llm.py           # Gemini and OpenAI-compatible (Ollama, llama.cpp) clients
│   ├── setup_llm.py     # setup wizard, status check, Ollama auto-start
│   ├── evaluate.py      # evaluation harness (14 requests, pass/fail criteria)
│   └── recommender.py   # original scoring and ranking (Module 3)
├── scripts/build_catalog.py   # builds data/songs.csv from the Spotify Tracks Dataset
├── data/
│   ├── songs.csv               # 1,200 real Spotify tracks
│   ├── songs_original.csv      # the 20 made-up songs from Module 3
│   └── knowledge/              # genres.md, moods.md, activities.md
├── tests/               # test_recommender.py (original), test_agent.py, test_catalog.py
├── diagrams/architecture.mmd
├── docs/
│   ├── evaluation/             # saved evaluation results (markdown + JSON)
│   ├── original_project.md     # Module 3 documentation and experiments
│   └── original_model_card.md  # Module 3 model card
├── model_card.md
└── logs/                # traces and agent.log (created at run time, git-ignored)
```
