"""
Tests for the agent, retrieval, guardrails and setup helpers.

The LLM is replaced by FakeLLM, which returns scripted answers per step, so
these tests need no network or API key and always give the same result.
"""

import pytest

from src import agent as agent_module
from src import guardrails, setup_llm
from src.agent import MusicAgent, offline_plan
from src.knowledge import KnowledgeBase
from src import llm
from src.llm import LLMError, to_gemini_schema
from src.recommender import load_songs, recommend_songs, score_song

SONGS = load_songs("data/songs.csv")
KB = KnowledgeBase.from_dir()
GENRES = {s["genre"] for s in SONGS}
MOODS = {s["mood"] for s in SONGS}
STUDY_PROFILE = {"rationale": "study", "genre": "lofi", "mood": "focused", "energy": 0.4,
                 "likes_acoustic": None, "wants_instrumental": True, "catalog_gap": None}


class FakeLLM:
    """Returns queued answers for each step; an Exception in the queue is raised instead."""

    name = "fake"

    def __init__(self, plan=(), critique=(), explain=()):
        self.queues = {agent_module.PLANNER_SYSTEM: list(plan),
                       agent_module.CRITIC_SYSTEM: list(critique),
                       agent_module.EXPLAINER_SYSTEM: list(explain)}
        self.prompts = []

    def generate_json(self, prompt, schema, system=None, temperature=0.2):
        self.prompts.append(prompt)
        queue = self.queues[system]
        if not queue:
            raise LLMError("no scripted answer left")
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def make_agent(llm, **options):
    return MusicAgent(SONGS, KB, llm, log_dir=None, **options)


def explain_all(song_ids, why="Fits the request [genres:lofi]."):
    return {"summary": "A calm list.", "picks": [{"song_id": i, "why": why} for i in song_ids]}


# --- Knowledge base -------------------------------------------------------

def test_knowledge_base_covers_every_catalog_genre_and_mood():
    assert set(KB.titles("genres")) == GENRES
    assert set(KB.titles("moods")) == MOODS


def test_activity_profiles_only_use_catalog_labels():
    for title in KB.titles("activities"):
        profile = KB.get(f"activities:{title}").profile()
        assert profile["genre"] in GENRES | {"any"}, title
        assert profile["mood"] in MOODS | {"any"}, title


@pytest.mark.parametrize("request_text, source, expected", [
    ("I want some rap", "genres", "hip hop"),          # synonym from the aliases
    ("lofi beats please", "genres", "lofi"),           # "lofi" matches the alias "lo-fi"
    ("music for working out", "activities", "workout"),  # longer alias beats "working"
])
def test_find_mentions_uses_aliases(request_text, source, expected):
    assert KB.find_mentions(request_text, source)[0][0].title == expected


def test_search_ignores_single_letters_like_possessive_s():
    ids = [p.id for p, _ in KB.search("polka music for my grandma's birthday party")]
    assert ids[0] == "activities:party"
    assert not {"genres:blues", "genres:bluegrass", "genres:indie pop"} & set(ids)  # matched only by "s"


def test_search_ranks_the_relevant_note_first():
    assert KB.search("music for my yoga and meditation practice", k=1)[0][0].id == "activities:meditation"


# --- Offline planner --------------------------------------------------------

def test_offline_plan_reads_situation_and_vocals():
    profile, _, _ = offline_plan("music for studying, no vocals", KB)
    assert profile["genre"] == "lofi" and profile["wants_instrumental"] is True


def test_offline_plan_reports_missing_genre():
    _, notes, _ = offline_plan("polka for my grandma", KB)
    assert any("no polka" in note for note in notes)


# --- Guardrails ---------------------------------------------------------------

def test_check_request_rejects_empty_and_trims_long_text():
    with pytest.raises(ValueError):
        guardrails.check_request("   ")
    text, notes = guardrails.check_request("rock " * 200)
    assert len(text) == guardrails.MAX_REQUEST_CHARS and notes


def test_check_profile_normalises_labels_but_rejects_unknown_ones():
    ok = guardrails.check_profile({"genre": "Lo-Fi", "mood": "chill", "energy": "0.4"}, GENRES, MOODS)
    assert ok["energy"] == 0.4
    with pytest.raises(ValueError, match="not in the catalog"):
        guardrails.check_profile({"genre": "lofi", "mood": "Calm", "energy": 0.4}, GENRES, MOODS)


def test_check_results_flags_vocals_when_instrumental_was_asked():
    profile = {"genre": "pop", "mood": "happy", "energy": 0.8, "wants_instrumental": True}
    issues = guardrails.check_results(profile, recommend_songs(profile, SONGS, 3))
    assert any("has vocals" in issue for issue in issues)


def test_any_label_skips_the_rule_and_lowers_confidence():
    _, reasons = score_song({"genre": "any", "mood": "any", "energy": 0.5}, SONGS[0])
    assert not any("genre" in r or "mood" in r for r in reasons)
    assert guardrails.confidence({"genre": "any", "mood": "any", "energy": 0.5}, 2.45) < 0.5


# --- Agent loop -----------------------------------------------------------------

def test_agent_repairs_an_invalid_profile():
    bad = {**STUDY_PROFILE, "energy": 1.7}
    llm = FakeLLM(plan=[bad, STUDY_PROFILE], critique=[{"problems": [], "satisfied": True, "revised_profile": None}])
    result = make_agent(llm, explain=False).run("music for studying")
    steps = [s["step"] for s in result.steps]
    assert steps.count("validate") == 1 and result.profile["energy"] == 0.4
    assert "energy must be between 0 and 1" in llm.prompts[1]  # the error was sent back to the model


def test_agent_falls_back_to_offline_when_the_llm_fails():
    llm = FakeLLM(plan=[LLMError("HTTP 503")])
    result = make_agent(llm).run("music for studying, no vocals")
    assert result.mode == "offline"
    assert any("unavailable" in note for note in result.notes)
    assert result.recommendations[0][0]["genre"] == "lofi"


def test_revision_that_drops_a_stated_preference_is_rejected():
    revised = {"genre": "pop", "mood": "happy", "energy": 0.8, "likes_acoustic": None, "wants_instrumental": None}
    llm = FakeLLM(plan=[STUDY_PROFILE],
                  critique=[{"problems": ["try pop"], "satisfied": False, "revised_profile": revised}])
    result = make_agent(llm, explain=False).run("music for studying, no vocals")
    revise_step = next(s for s in result.steps if s["step"] == "revise")
    assert revise_step["accepted"] is False and result.profile["genre"] == "lofi"


def test_explanations_with_wrong_song_ids_fall_back_to_rule_based():
    llm = FakeLLM(plan=[STUDY_PROFILE], critique=[{"problems": [], "satisfied": True, "revised_profile": None}],
                  explain=[explain_all([999])])
    result = make_agent(llm).run("music for studying")
    assert any("failed the output check" in note for note in result.notes)
    assert len(result.explanations) == len(result.recommendations)


def test_unknown_citations_are_removed_from_explanations():
    ids = [s["id"] for s, _, _ in recommend_songs(guardrails.clean_profile(STUDY_PROFILE), SONGS, 5)]
    llm = FakeLLM(plan=[STUDY_PROFILE], critique=[{"problems": [], "satisfied": True, "revised_profile": None}],
                  explain=[explain_all(ids, why="Great pick [made:up] [genres:lofi].")])
    result = make_agent(llm).run("music for studying")
    assert all("[made:up]" not in text for text in result.explanations.values())
    assert any("[genres:lofi]" in text for text in result.explanations.values())


# --- Setup and client helpers ---------------------------------------------------

def test_write_env_updates_and_removes_keys(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nGEMINI_API_KEY=abc\nLLM_MODEL=old\n")
    monkeypatch.setattr(setup_llm.os, "environ", {})
    setup_llm.write_env({"LLM_PROVIDER": "ollama", "LLM_MODEL": None}, path=env)
    assert env.read_text() == "# comment\nGEMINI_API_KEY=abc\nLLM_PROVIDER=ollama\n"


def test_gemini_schema_conversion():
    converted = to_gemini_schema({"type": "object", "properties": {"x": {"type": ["boolean", "null"]}},
                                  "required": ["x"], "additionalProperties": False})
    assert converted == {"type": "OBJECT", "required": ["x"], "propertyOrdering": ["x"],
                         "properties": {"x": {"type": "BOOLEAN", "nullable": True}}}


def test_provider_override_ignores_the_other_providers_model(monkeypatch):
    monkeypatch.setattr(llm, "load_env", lambda *a, **k: None)
    for key, value in {"LLM_PROVIDER": "ollama", "LLM_MODEL": "qwen2.5:7b", "GEMINI_API_KEY": "test-key"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert llm.client_from_env().model == "qwen2.5:7b"
    gemini = llm.client_from_env("gemini")
    assert gemini.provider == "gemini" and gemini.model == llm.PROVIDERS["gemini"][1]
