# 🎧 VibeMatch AI: a music assistant that checks its own work

Tell VibeMatch what you want to hear in plain English, like *"something to get me through a late night coding session, nothing with lyrics"*, and it recommends songs from its catalog and explains every pick. Behind that one sentence, an AI agent looks up notes about genres, moods and listening situations, turns your words into a taste profile, ranks songs with a transparent scoring formula, reviews its own results, and explains them using only facts it can point to.

**Why it matters:** language models are good at understanding what people mean but bad at being trustworthy decision-makers: they can invent labels, ignore constraints or state guesses with confidence. VibeMatch uses the model only where it is strong (reading the request, judging fit, writing explanations) and keeps the ranking in deterministic, tested code. Every AI output is validated before it is used, every step is logged, and if the AI fails or isn't configured the system keeps working in an offline mode and says so.

---

## The original project: Music Recommender Simulation (Module 3)

This project extends my **Music Recommender Simulation** from Module 3 (*VibeMatch 1.0*). That system was a content-based recommender: it scored a 20-song catalog against a structured taste profile (favorite genre, mood, target energy, and optional acoustic and instrumental preferences) and returned the top 5 songs, each with a point-by-point explanation such as *"genre match: lofi (+2.00)"*. It worked well, but only for someone who could fill in an exact profile, and it could not tell when its own results missed the point. Its full documentation, five experiments and sample outputs are in [docs/original_project.md](docs/original_project.md).

### What's new in the final version

| Feature | What it does | Where |
| --- | --- | --- |
| **Plain-English requests** | `--ask "..."` instead of hand-written profiles | [src/main.py](src/main.py) |
| **Agentic workflow** | Plans a profile, checks it, recommends, critiques its own results and may revise once, then explains | [src/agent.py](src/agent.py) |
| **Retrieval (RAG)** | Looks up notes from a hand-written knowledge base (17 genres, 16 moods, 15 listening situations) and uses them to plan and to ground explanations | [src/knowledge.py](src/knowledge.py), [data/knowledge/](data/knowledge/) |
| **Guardrails** | Validates the request, the AI's profile, the results and the AI's explanations | [src/guardrails.py](src/guardrails.py) |
| **Choice of AI backend** | Gemini, or a local model through Ollama or llama.cpp, or no AI at all | [src/llm.py](src/llm.py) |
| **Setup wizard** | Detects what's installed, saves settings, starts Ollama, offers model downloads | [src/setup_llm.py](src/setup_llm.py) |
| **Logging** | Every agent step is saved as a JSON trace in `logs/` | [src/agent.py](src/agent.py) |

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
    songs[("data/songs.csv<br/>20 songs")]
    llm["LLM backend - src/llm.py<br/>Gemini API or local Ollama / llama.cpp<br/>retries, errors raised as LLMError"]
    output(["Terminal output - src/main.py<br/>interpreted profile, top k with explanations,<br/>confidence, catalog notes, check warnings"])
    trace[("logs/trace-*.json + logs/agent.log<br/>every step, prompt result and decision")]

    subgraph humans["Human and automated checking"]
        review["👤 Listener / developer<br/>reads explanations, warnings<br/>and saved traces"]
        pytest["pytest: 31 tests<br/>test_recommender.py + test_agent.py<br/>fake LLM with scripted bad answers"]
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
```

**How a request flows through the system:**

1. **Guard input:** empty or symbol-only requests are rejected; very long ones are shortened.
2. **Retrieve:** a BM25 keyword search picks the 5 most relevant notes from the knowledge base (for example `activities:coding` and `genres:lofi` for a coding request).
3. **Plan:** the LLM reads the request and the notes and returns a taste profile as JSON. A schema limits genre and mood to labels that actually exist in the catalog (or `any`).
4. **Validate and repair:** the profile is checked (labels, types, energy between 0 and 1). If it fails, the error is sent back to the LLM to fix, up to 2 times; after that, or if the LLM can't be reached, the **offline planner** builds the profile from alias matches in the knowledge base.
5. **Recommend:** the original scoring formula ranks all 20 songs. The AI never sets scores.
6. **Rule checks:** code checks the list against the profile: weak overall match, songs with vocals when you asked for none, energy far from the target, wrong sound.
7. **Self-critique:** the LLM reviews the list. If it finds a real problem it proposes a revised profile, which is accepted only if it keeps every preference you stated and doesn't make the rule checks worse.
8. **Explain:** the LLM explains each pick using the score breakdown and the retrieved notes, citing them like `[genres:lofi]`. A guardrail requires one explanation per song and strips citations of notes that were never retrieved; if the output is malformed, rule-based explanations are shown instead.

**Where humans and tests check the AI:** the output shows how the request was understood, a confidence score, any catalog limitations and every failed check, so the listener can judge the result. The full trace of every step is saved to `logs/` for the developer, and 31 automated tests (see [Testing summary](#testing-summary)) check the scoring, the guardrails and every fallback path.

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

6. **Run the tests**

   ```bash
   python -m pytest
   ```

**All options:** `--ask TEXT`, `--setup`, `--check`, `--offline`, `--provider gemini|ollama|llamacpp`, `--model NAME`, `--trace`, `--no-self-check`, `-k 1-20`. The original profile modes still work: `python -m src.main` (four standard profiles), `--profile NAME` and `--edge-cases`.

---

## Sample interactions

All outputs below are unedited runs with Gemini (`gemini-flash-latest`) and `-k 3` to keep them short. Each took 2–3 minutes on Gemini's free tier; the full step-by-step traces were saved to `logs/`.

### 1. A situation, not a genre: "late night coding, nothing with lyrics"

The request never names a genre or mood. Retrieval found the `activities:coding` and `genres:lofi` notes, the planner read "nothing with lyrics" as `instrumental yes`, and every explanation cites the notes it used.

```text
$ python -m src.main --ask "I need something to get me through a late night coding session, nothing with lyrics" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "I need something to get me through a late night coding
  session, nothing with lyrics"
Planner: gemini (gemini-flash-latest)
Understood as: genre lofi · mood focused · energy 0.45 · instrumental yes
Reasoning: Late-night coding aligns with the coding activity
  profile, which calls for focused instrumental lofi beats.
Confidence: 97%  ███████████████████░

Top 3 recommendations:
----------------------------------------------------------------
#1  Focus Flow  ·  LoRoom
    lofi / focused
    Score 6.05 / 6.25  ███████████████████░
    💬 This track matches your focused mood and target energy
       closely at 0.40, offering a steady instrumental backdrop
       without vocals to keep your concentration sharp
       [genres:lofi][activities:coding].
    Why:
      • genre match: lofi                             +2.00
      • mood match: focused                           +1.00
      • energy 0.40 vs. your target 0.45              +2.38
      • instrumental, instrumentalness 0.90           +0.68
----------------------------------------------------------------
#2  Midnight Coding  ·  LoRoom
    lofi / chill
    Score 5.58 / 6.25  ██████████████████░░
    💬 With a high instrumentalness score of 0.88 and an energy
       level of 0.42 right near your goal, its chill lofi sound
       is well-suited for long focus sessions
       [genres:lofi][activities:coding].
    Why:
      • genre match: lofi                             +2.00
      • similar mood: chill ~ focused                 +0.50
      • energy 0.42 vs. your target 0.45              +2.42
      • instrumental, instrumentalness 0.88           +0.66
----------------------------------------------------------------
#3  Library Rain  ·  Paper Lanterns
    lofi / chill
    Score 5.44 / 6.25  █████████████████░░░
    💬 Featuring an instrumentalness rating of 0.92 and gentle
       acoustic texture, this mellow track provides a calm
       background that will never distract you with lyrics
       [genres:lofi][activities:coding].
    Why:
      • genre match: lofi                             +2.00
      • similar mood: chill ~ focused                 +0.50
      • energy 0.35 vs. your target 0.45              +2.25
      • instrumental, instrumentalness 0.92           +0.69
----------------------------------------------------------------
Summary: Here are three chill, instrumental lofi tracks to power
  your late-night coding session, which make up all the lofi
  offerings in our catalog [genres:lofi][activities:coding].
✅ Automatic checks: no problems found.
Trace saved to logs/trace-20261206-130037-841092.json
================================================================
```

### 2. Something the catalog doesn't have: "polka for my grandma's birthday party"

The planner says up front that there is no polka and substitutes folk. The rule checks then catch two real problems with the list (a slow, sad song for a party, and a non-acoustic song), and the explanations mention them instead of hiding them. This run also exposed a weakness, described in [Testing summary](#testing-summary): the self-critique judged this list "satisfied" despite the failed checks.

```text
$ python -m src.main --ask "polka music for my grandma's birthday party" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "polka music for my grandma's birthday party"
Planner: gemini (gemini-flash-latest)
Understood as: genre folk · mood happy · energy 0.75 · acoustic yes
Reasoning: Polka is lively, upbeat traditional dance music
  suited for a celebration, but the catalog lacks polka, so folk
  is the closest substitute. A birthday party calls for a happy,
  energetic mood.
ℹ️  The catalog has no polka, so I used folk.
Confidence: 63%  █████████████░░░░░░░

Top 3 recommendations:
----------------------------------------------------------------
#1  Last Train Out  ·  Grey Harbor
    folk / sad
    Score 3.79 / 6.00  █████████████░░░░░░░
    💬 This acoustic folk track matches your genre preference
       [genres:folk], but an automatic check flagged that its
       sad mood and 0.30 energy are far below your 0.75 target.
    Why:
      • genre match: folk                             +2.00
      • energy 0.30 vs. your target 0.75              +1.38
      • acoustic sound, acousticness 0.82             +0.41
----------------------------------------------------------------
#2  Rooftop Lights  ·  Indigo Parade
    indie pop / happy
    Score 3.65 / 6.00  ████████████░░░░░░░░
    💬 With a happy mood and 0.76 energy, this indie pop song
       closely matches your energy target while offering sweet
       vocals and a lighter sound related to folk [genres:indie
       pop].
    Why:
      • mood match: happy                             +1.00
      • energy 0.76 vs. your target 0.75              +2.48
      • acoustic sound, acousticness 0.35             +0.17
----------------------------------------------------------------
#3  Sunrise City  ·  Neon Echo
    pop / happy
    Score 3.42 / 6.00  ███████████░░░░░░░░░
    💬 This upbeat, happy pop song delivers high energy (0.82)
       well-suited for a party [activities:party][genres:pop],
       though an automatic check flagged that it features
       electronic production rather than being acoustic
       [genres:pop].
    Why:
      • mood match: happy                             +1.00
      • energy 0.82 vs. your target 0.75              +2.33
      • acoustic sound, acousticness 0.18             +0.09
----------------------------------------------------------------
Summary: While we do not have polka music in our catalog, these
  upbeat folk, indie pop, and pop tracks were chosen to bring a
  cheerful mood to your grandma's party [activities:party].
⚠️  Automatic checks:
   • #1 Last Train Out has energy 0.30, far from the target
     0.75.
   • #3 Sunrise City is not acoustic (acousticness 0.18).
Trace saved to logs/trace-20261206-130010-468125.json
================================================================
```

### 3. Emotional, indirect language: "something to wallow in after a breakup"

The planner combined the breakup situation (sad, slow) with "it's raining" and inferred an acoustic preference that the listener never stated. Genre is `any`, so the genre rule is skipped and the maximum score is 4.00.

```text
$ python -m src.main --ask "something to wallow in after a breakup, it's raining and I just want to feel sad" -k 3
================================================================
                       🎵  MUSIC ASSISTANT                       
================================================================
Request: "something to wallow in after a breakup, it's raining
  and I just want to feel sad"
Planner: gemini (gemini-flash-latest)
Understood as: genre any · mood sad · energy 0.30 · acoustic yes
Reasoning: Breakup is a listening situation calling for sad,
  low-energy music to match the mood, which typically leans
  acoustic.
Confidence: 98%  ████████████████████

Top 3 recommendations:
----------------------------------------------------------------
#1  Last Train Out  ·  Grey Harbor
    folk / sad
    Score 3.91 / 4.00  ████████████████████
    💬 This acoustic folk track perfectly matches your 0.30
       energy target and sad mood, making it ideal for a rainy
       breakup [genres:folk][activities:breakup].
    Why:
      • mood match: sad                               +1.00
      • energy 0.30 vs. your target 0.30              +2.50
      • acoustic sound, acousticness 0.82             +0.41
----------------------------------------------------------------
#2  Requiem for Autumn  ·  Elm Quartet
    classical / melancholy
    Score 3.28 / 4.00  ████████████████░░░░
    💬 With a melancholy mood and high acousticness, this calm
       classical piece provides a gentle, instrumental space for
       reflection [genres:classical].
    Why:
      • similar mood: melancholy ~ sad                +0.50
      • energy 0.22 vs. your target 0.30              +2.30
      • acoustic sound, acousticness 0.95             +0.47
----------------------------------------------------------------
#3  Spacewalk Thoughts  ·  Orbit Bloom
    ambient / chill
    Score 2.91 / 4.00  ███████████████░░░░░
    💬 Although its mood is chill rather than sad, this slow
       ambient track matches your acoustic preference and
       creates a quiet, low-energy atmosphere [genres:ambient].
    Why:
      • energy 0.28 vs. your target 0.30              +2.45
      • acoustic sound, acousticness 0.92             +0.46
----------------------------------------------------------------
Summary: Here is a quiet, acoustic set of songs to help you sit
  with your feelings on a rainy day, though the catalog reaches
  into chill ambient music alongside sad folk
  [genres:folk][genres:ambient].
✅ Automatic checks: no problems found.
Trace saved to logs/trace-20261206-130056-074815.json
================================================================
```

### 4. The same requests without AI, and a rejected request

With `--offline`, the keyword planner reads the knowledge base's aliases instead of calling a model:

| Request | Offline profile | Offline top 3 | Compared with Gemini |
| --- | --- | --- | --- |
| late night coding, no lyrics | lofi · focused · 0.45 · instrumental | Focus Flow, Midnight Coding, Library Rain | Identical |
| polka, grandma's birthday party | any · happy · 0.85 · not acoustic | Sunrise City, Rooftop Lights, Neon Euphoria | Different: offline matched "party" and ignored polka; arguably the better party list |
| breakup, raining, sad | any · sad · 0.30 | Last Train Out, Requiem for Autumn, Spacewalk Thoughts | Same songs; offline missed the acoustic inference |

The input guardrail stops requests that contain no words before anything else runs (exit code 2):

```text
$ python -m src.main --ask "???"
⚠️  please describe the music you want, e.g. 'calm music for studying'
```

---

## Design decisions

**The AI chooses the profile; it never chooses the ranking.** The scoring formula from Module 3 is transparent, tested and documented in five experiments. Letting the LLM rank songs directly would have been simpler, but it would make every result unexplainable and untestable. The trade-off: the system can only be as good as the formula, so a request the five scoring features can't express (lyrics, language, a specific artist) can only be approximated, and the planner is told to say so.

**Constrain first, then validate.** In the first live test, before any constraints, Gemini answered a study request with `"genre": "Lo-Fi", "mood": "Calm"`, and "Calm" isn't a mood in the catalog. Now a JSON schema limits genre and mood to catalog labels, and a validator still checks everything, because local models and other providers don't all enforce schemas strictly. Validation errors go back to the model to fix rather than being silently patched, so the trace shows exactly what went wrong.

**A small hand-written knowledge base with keyword search, not embeddings.** Forty-eight short sections are enough to describe this catalog, and BM25 needs no extra libraries or model downloads. Each note also states what the catalog actually contains ("only one rock song"), which lets explanations be honest about gaps. The trade-off is that keyword search misses paraphrases; the LLM covers most of that, and the offline planner relies on a list of aliases.

**Self-critique with objective acceptance rules.** An LLM reviewing its own work can talk itself into a worse answer. A revision is accepted only if it keeps every preference the listener stated and doesn't increase the number of rule-check failures, and there is at most one revision round, to limit cost and latency.

**Always have a fallback.** Every LLM call can fail (rate limits, timeouts, no key), so every step has a deterministic fallback: offline planner, no critique, rule-based explanations. The output always says which planner produced the profile and why it fell back. This also makes the project reproducible for anyone without an API key.

**Standard library only, with a choice of backend.** No SDKs means nothing to install and nothing to break. The client speaks Gemini's API and the OpenAI-style API that Ollama, llama.cpp and LM Studio all provide, so the same code can run fully locally for privacy and zero cost. The trade-off: small local models follow the format less reliably, and the free Gemini tier can be slow (25–85 seconds per call during testing, three calls per request).

---

## Testing summary

**Automated tests: 31 of 31 pass** (`python -m pytest`, under a second, no network or API key needed).

- **12 original tests** cover scoring, label clean-up ("Lo-Fi " = "lofi") and profile validation.
- **19 new tests** in [tests/test_agent.py](tests/test_agent.py) replace the LLM with a fake that returns scripted answers, including deliberately bad ones, so every guardrail and fallback can be checked without a real model:
  - **Knowledge base:** covers every catalog genre and mood; aliases work ("rap" finds hip hop); search ranks the right note first.
  - **Profile validation:** accepts "Lo-Fi" but rejects the made-up mood "Calm".
  - **Repair loop:** an energy of 1.7 is rejected, the error is sent back to the model, and its corrected answer is used.
  - **Fallbacks:** when the model fails (HTTP 503), the agent falls back to the offline planner and says so.
  - **Self-critique:** a revision that drops the listener's "no vocals" request is refused.
  - **Explanations:** explanations for songs that aren't in the list trigger the rule-based fallback, and citations of notes that were never retrieved are stripped.
- **Regression check:** the 14 sample outputs in [docs/original_project.md](docs/original_project.md) were re-run after all the changes and are still identical.

**Live runs with Gemini:** four full requests (the coding request twice, plus the polka and breakup samples). All four completed every step, no profile needed repairing, and every explanation passed the citation check.

| What worked | What didn't |
| --- | --- |
| The schema plus validation: Gemini's first unconstrained answer used labels the catalog doesn't have ("Lo-Fi", "Calm"); with the schema, every live profile was valid on the first try | **Speed:** 120–166 seconds per request on the free tier (planning 39–84 s, critique 24–64 s, explanations 29–42 s). One test call timed out, so I cut the retries: a stuck call now falls back after about 3 minutes instead of about 8 |
| Honesty about gaps: the polka request got a clear "no polka, using folk" note, and the failed checks were shown and repeated in the explanations | **The self-critique is too lenient:** it said "satisfied" in all four runs, including the polka list with two failed checks and a sad song at the top of a party playlist. The revision path is proven only by the scripted tests |
| Fallbacks: with no key, a failed call or `--offline`, the same request still gets sensible results and a note explaining why | **The AI didn't beat keywords on easy requests:** the offline planner chose the same or comparable songs for all three samples. The AI's real gains were the explanations and inferences like "raining, so acoustic" |

**Bugs found while building, all fixed:**

- **False confidence:** requests the offline planner couldn't understand ("asdf qwerty") showed 98% confidence, because a profile with no genre or mood has a tiny maximum score. Such guesses are now scored against a full match and flagged.
- **A bad alias:** the mood alias "love" made "I love rock music" a romantic request. It was removed.

**Known limitations, not fixed:**

- **Mood words beat the situation:** the offline planner turns "calm music for studying" into mood `relaxed` rather than `focused`, because the mood word overrides the study profile.
- **Local models are untested end-to-end:** the Ollama and llama.cpp path is built, and its configuration is unit-tested, but it hasn't been run with a real local model yet.

**What I learned:** the guardrails mattered more than the prompts. Every real problem was caught or fixed by code around the model, not by rewording instructions. And a handful of runs can't show whether the AI version is actually better than keywords. That needs a fixed set of test requests with expected results, run against both modes, which is the next step for this project.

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
│   └── recommender.py   # original scoring and ranking (Module 3)
├── data/
│   ├── songs.csv        # 20-song catalog
│   └── knowledge/       # genres.md, moods.md, activities.md
├── tests/               # test_recommender.py (original), test_agent.py (new)
├── diagrams/architecture.mmd
├── docs/original_project.md   # Module 3 documentation and experiments
├── model_card.md
└── logs/                # traces and agent.log (created at run time, git-ignored)
```
