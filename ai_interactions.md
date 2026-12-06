# AI Interactions Log

Two kinds of AI interaction are documented here: how I used an AI coding agent to build the project, and the reasoning traces of the agent inside the project.

---

## Agentic Workflow (SF8)

<!-- Draft written from what happened in this project. Rewrite it in your own words before submitting. -->

**What task did you give the agent?**

I used Claude Code (an AI coding agent working in my editor and terminal) to turn my Module 3 music recommender into the final applied AI system. I gave it one goal at a time:

1. Analyze the existing project and check whether my documentation matched what the code actually did.
2. Propose a direction for the final project, based on the rubric.
3. Build the agent with a Gemini backend.
4. Add local models and guided setup.
5. Replace the made-up songs with real data.
6. Build the evaluation and write the documentation.

**Prompts used (key ones, verbatim):**

- "please analyse and read through the project to get an undertanding of the work done to this point"
- "lets decide on a direction for the project based on that" (with the project requirements and rubric attached)
- "how would we do this with a local llm instead of gemini, using ollama or LLammaCPP etc"
- "can you do this in such a way that prompts others to set up or the program autsetups the llm requirements"
- "please update the sample songs to include real songs and data, populate as much as you can"

**What did the agent generate or change?**

- **New modules:** `src/agent.py`, `src/knowledge.py`, `src/guardrails.py`, `src/llm.py`, `src/setup_llm.py`, `src/evaluate.py` and `scripts/build_catalog.py`.
- **Knowledge base:** `data/knowledge/`.
- **Tests:** 30 new tests (42 in total).
- **Diagram and docs:** the architecture diagram, the README, and the new model card.
- **Commands it ran:** the test suite, live runs against Gemini and Ollama, the evaluation harness, and the catalog build from the Spotify Tracks Dataset, which it found in the browser and downloaded only after asking me.

**What did you verify or fix manually?**

- **I made the decisions:** the direction, the backends (I added local models), the catalog size, keeping the original catalog, and what to keep from Module 3.
- **I reviewed the live outputs.** Testing found several real problems in AI-written code:
  - unrecognized requests showed 98% confidence
  - a bad alias turned "I love rock music" into a romantic request
  - a provider-override bug sent my Ollama model name to Gemini, so the first Gemini evaluation quietly ran offline
  - a mood rule labelled drill rap as romantic
  - the search treated the "s" in "grandma's" as a word, which retrieved unrelated notes
- **Not everything the agent wrote was accurate, including its corrections.** The first README description of the polka run said the self-critique rejected a list of punk songs. The agent then "corrected" this to say the list wasn't punk at all. Checking the trace against `data/songs.csv` showed that both versions were wrong: two of the three songs (Jimmy Eat World's "The Middle" and Cage the Elephant's "Ain't No Rest for the Wicked") are in the catalog's punk genre, and the third is synth-pop. The description now matches the data. The lesson: a confident correction needs the same checking as the original claim.

---

## Agent reasoning traces (from the system itself)

Every request the music agent handles is saved as a JSON trace: each step, its timing, the model's raw answer, and every decision. Three traces from the README's sample runs are committed:

| Trace | Request | What it shows |
| --- | --- | --- |
| [docs/traces/coding-no-lyrics.json](docs/traces/coding-no-lyrics.json) | "I need something to get me through a late night coding session, nothing with lyrics" | Retrieval → plan → rule checks → critique satisfied → explanations |
| [docs/traces/polka-self-critique-revision.json](docs/traces/polka-self-critique-revision.json) | "polka music for my grandma's birthday party" | The critique rejects the first list and a revised profile is accepted |
| [docs/traces/breakup-rainy.json](docs/traces/breakup-rainy.json) | "something to wallow in after a breakup, it's raining and I just want to feel sad" | An inferred acoustic preference; the critique is satisfied |

**Excerpt: the polka trace's decision chain** (local model `qwen2.5:7b`; the plan's rationale text is shortened here, and the full version is in the file):

```json
[
  {
    "step": "retrieve",
    "seconds": 0.0,
    "passages": [
      "activities:party",
      "genres:latin",
      "genres:blues",
      "genres:bluegrass",
      "genres:indie pop"
    ]
  },
  {
    "step": "plan",
    "seconds": 18.02,
    "attempt": 1,
    "model": "ollama (qwen2.5:7b)",
    "raw": {
      "genre": "any",
      "mood": "happy",
      "energy": 0.85,
      "likes_acoustic": null,
      "wants_instrumental": null,
      "catalog_gap": "The catalog lacks direct polka music, but we can use related upbeat dance music as a substitute."
    },
    "ok": true
  },
  {
    "step": "recommend",
    "seconds": 0.01,
    "profile": {
      "genre": "any",
      "mood": "happy",
      "energy": 0.85
    },
    "top": [
      "Heaven Is a Place On Earth",
      "The Middle",
      "Ain't No Rest for the Wicked"
    ],
    "scores": [
      3.5,
      3.5,
      3.5
    ]
  },
  {
    "step": "check",
    "seconds": 0.0,
    "issues": []
  },
  {
    "step": "critique",
    "seconds": 5.68,
    "round": 1,
    "satisfied": false,
    "problems": [
      "The recommended songs are punk, which is not a polka genre."
    ],
    "revised_profile": {
      "genre": "any",
      "mood": "happy",
      "energy": 0.85,
      "likes_acoustic": false,
      "wants_instrumental": false
    }
  },
  {
    "step": "revise",
    "seconds": 0.02,
    "round": 1,
    "accepted": true,
    "profile": {
      "genre": "any",
      "mood": "happy",
      "energy": 0.85,
      "likes_acoustic": false,
      "wants_instrumental": false
    },
    "top": [
      "This Charming Man",
      "Heaven Is a Place On Earth",
      "Missing - Todd Terry Remix / Radio Edit"
    ],
    "issues": [],
    "reason": "no more rule violations than before"
  }
]
```

Reading it step by step:

1. Retrieval found the `activities:party` note, plus four unrelated genre notes. This trace revealed why: the "s" in "grandma's" was treated as a search word and matched every note containing a possessive. That bug is now fixed: the request now retrieves the party note and the latin note (which really does describe reggaeton as a party staple).
2. The planner chose `genre: any, mood: happy, energy: 0.85` and reported the catalog gap.
3. The rule checks passed.
4. The critique said "the recommended songs are punk, which is not a polka genre." That was mostly accurate: two of the three songs (Jimmy Eat World and Cage the Elephant) are in the catalog's punk genre, and the third (Belinda Carlisle) is synth-pop. But the complaint couldn't be fixed, because the catalog has no polka.
5. The critique's revision didn't address its own complaint: it kept `genre: any` and only added "not acoustic" and "with vocals". The acceptance rule allowed it, because it didn't increase rule-check failures and didn't change a stated preference. The revised list still starts with a punk song (The Smiths' "This Charming Man").

This trace is how I found that the acceptance rules don't stop a revision from *adding* preferences (see the model card).

---

## Design Pattern (SF10)

**Which design pattern did you use?**

**Strategy.** The agent needs "something that turns a prompt and a JSON schema into JSON", and there are interchangeable strategies for it.

**How did AI help you brainstorm or implement it?**

The first version only talked to Gemini. When I asked how to use a local model through Ollama or llama.cpp, the agent pointed out that both servers offer the same OpenAI-style API with JSON-schema output. So one shared interface with two implementations could cover every backend, without changing the agent at all.

**How does the pattern appear in your final code?**

- **Interface:** `LLMClient` in [src/llm.py](src/llm.py) defines `generate_json(prompt, schema, system)`, plus shared retry and JSON parsing.
- **Concrete strategies:** `GeminiClient` (Gemini REST API) and `OpenAICompatClient` (Ollama, llama.cpp, LM Studio).
- **Choosing a strategy:** `client_from_env()` picks one from `LLM_PROVIDER`, set by the `--setup` wizard or `--provider`.
- **The context:** `MusicAgent` in [src/agent.py](src/agent.py) only ever calls `generate_json`. In the tests, a `FakeLLM` is a third strategy that returns scripted answers. With no strategy configured, the agent uses its deterministic offline planner instead.
