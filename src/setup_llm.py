"""
First-run setup and pre-flight checks for the AI backend.

    python -m src.main --setup    interactive wizard: choose Gemini, Ollama, llama.cpp or offline
    python -m src.main --check    report what is configured and whether it is reachable

The wizard saves its choices to .env (git-ignored). Before each AI run,
prepare_client() makes sure the chosen backend is usable: for Ollama it can
start the local server and, after asking, download the model. It never installs
system software and never prompts when the program isn't run interactively;
in that case the agent falls back to offline mode and says why.
"""

import getpass
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

try:
    from src import llm
except ImportError:  # running from inside src/
    import llm

OLLAMA_INSTALL_HINT = ("Install Ollama from https://ollama.com/download "
                       "(on a Mac you can also run: brew install ollama), then run --setup again.")
RECOMMENDED_OLLAMA_MODELS = [
    ("qwen2.5:7b", "about 4.7 GB, reliable JSON output (recommended, needs ~8 GB RAM)"),
    ("llama3.1:8b", "about 4.9 GB, good all-rounder (needs ~8 GB RAM)"),
    ("gemma3:4b", "about 3.3 GB, lighter, less reliable"),
]
SERVER_LOG = Path(__file__).resolve().parent.parent / "logs" / "ollama-serve.log"


def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


# --------------------------------------------------------------------------
# .env handling
# --------------------------------------------------------------------------

def write_env(updates: Dict[str, Optional[str]], path: Path = llm.ENV_FILE) -> None:
    """Sets (or with None, removes) keys in .env, keeping every other line; file is private (0600)."""
    lines = path.read_text().splitlines() if path.exists() else []
    remaining = dict(updates)
    kept = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in remaining:
            value = remaining.pop(key)
            if value is not None:
                kept.append(f"{key}={value}")
        else:
            kept.append(line)
    kept += [f"{key}={value}" for key, value in remaining.items() if value is not None]
    path.write_text("\n".join(kept) + "\n")
    path.chmod(0o600)
    for key, value in updates.items():  # make the change visible to this process too
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------

def _get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 3) -> Optional[Dict]:
    try:
        request = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        return None


def ollama_root(base_url: str) -> str:
    """http://localhost:11434/v1 -> http://localhost:11434 (Ollama's native API)."""
    return base_url.rstrip("/").removesuffix("/v1")


def ollama_models(base_url: str = llm.PROVIDERS["ollama"][0]) -> Optional[List[str]]:
    """Names of downloaded models, or None if the Ollama server isn't reachable."""
    data = _get_json(f"{ollama_root(base_url)}/api/tags")
    return None if data is None else [m.get("name", "") for m in data.get("models", [])]


def llamacpp_running(base_url: str = llm.PROVIDERS["llamacpp"][0]) -> bool:
    return _get_json(f"{base_url.rstrip('/')}/models") is not None


def gemini_key_works(api_key: str, model: str) -> Optional[str]:
    """Checks the key and model with a metadata request (no generation). Returns an error or None."""
    url = f"{llm.PROVIDERS['gemini'][0]}/models/{model}"
    try:
        request = urllib.request.Request(url, headers={"X-goog-api-key": api_key})
        with urllib.request.urlopen(request, timeout=15):
            return None
    except urllib.error.HTTPError as error:
        return f"HTTP {error.code}: {llm._short(error.read().decode(errors='replace'))}"
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return f"could not reach Google: {error}"


def detect() -> Dict:
    """What is available on this machine right now."""
    llm.load_env()
    models = ollama_models()
    return {
        "configured_provider": os.environ.get("LLM_PROVIDER", "").strip()
                               or ("gemini" if os.environ.get("GEMINI_API_KEY") else ""),
        "gemini_key": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "ollama_installed": shutil.which("ollama") is not None,
        "ollama_running": models is not None,
        "ollama_models": models or [],
        "llamacpp_running": llamacpp_running(),
    }


def report() -> str:
    """Human-readable status for --check."""
    status = detect()
    lines = ["AI backend status", "-----------------"]
    lines.append(f"Configured provider : {status['configured_provider'] or 'none (offline mode)'}")
    if os.environ.get("LLM_MODEL") or os.environ.get("GEMINI_MODEL"):
        lines.append(f"Configured model    : {os.environ.get('LLM_MODEL') or os.environ.get('GEMINI_MODEL')}")
    lines.append(f"Gemini API key      : {'set' if status['gemini_key'] else 'not set'}")
    lines.append(f"Ollama installed    : {'yes' if status['ollama_installed'] else 'no'}")
    lines.append(f"Ollama server       : {'running' if status['ollama_running'] else 'not running'}")
    if status["ollama_running"]:
        lines.append(f"Ollama models       : {', '.join(status['ollama_models']) or 'none downloaded'}")
    lines.append(f"llama.cpp server    : {'running' if status['llamacpp_running'] else 'not running'}")
    try:
        client = llm.client_from_env()
        problem = None if client is None else check_ready(client)
        verdict = ("offline mode (no AI backend configured)" if client is None
                   else f"ready: {client.name}" if problem is None else f"NOT ready: {problem}")
    except ValueError as error:
        verdict = f"NOT ready: {error}"
    lines.append(f"Result              : {verdict}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Making a backend ready
# --------------------------------------------------------------------------

def start_ollama(base_url: str, wait_seconds: float = 20) -> bool:
    """Starts `ollama serve` in the background and waits until it answers."""
    if shutil.which("ollama") is None:
        return False
    SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(SERVER_LOG, "ab") as log_file:
        subprocess.Popen(["ollama", "serve"], stdout=log_file, stderr=log_file,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if ollama_models(base_url) is not None:
            return True
        time.sleep(0.5)
    return False


def pull_ollama_model(model: str) -> bool:
    """Downloads a model with `ollama pull`, showing Ollama's own progress bar."""
    return subprocess.run(["ollama", "pull", model]).returncode == 0


def _has_model(models: List[str], model: str) -> bool:
    wanted = model if ":" in model else f"{model}:latest"
    return wanted in models or model in models


def check_ready(client) -> Optional[str]:
    """Returns None if the backend looks usable, else a short description of the problem."""
    if client.provider == "ollama":
        models = ollama_models(client.base_url)
        if models is None:
            return "the Ollama server is not running"
        if not _has_model(models, client.model):
            return f"the model {client.model} has not been downloaded"
    elif client.provider == "llamacpp" and not llamacpp_running(client.base_url):
        return f"no llama.cpp server is answering at {client.base_url}"
    return None


def prepare_client(client, ask: Callable[[str], str] = input,
                   interactive: Optional[bool] = None) -> Optional[str]:
    """Fixes what can be fixed safely; returns None when ready, else the reason it isn't.

    Starting the Ollama server needs no confirmation (it's quick and local,
    and OLLAMA_AUTOSTART=0 turns it off). Downloading a model always asks first.
    """
    interactive = is_interactive() if interactive is None else interactive
    problem = check_ready(client)
    if problem is None or client.provider != "ollama":
        return problem

    if "not running" in problem:
        if shutil.which("ollama") is None:
            return f"Ollama is not installed. {OLLAMA_INSTALL_HINT}"
        if os.environ.get("OLLAMA_AUTOSTART", "1") == "0":
            return problem + " (start it with: ollama serve)"
        print("Starting the Ollama server in the background...")
        if not start_ollama(client.base_url):
            return f"the Ollama server did not start; see {SERVER_LOG}"
        problem = check_ready(client)
        if problem is None:
            return None

    if "not been downloaded" in problem:
        if not interactive:
            return problem + f" (download it with: ollama pull {client.model})"
        answer = ask(f"The model {client.model} isn't downloaded yet. Download it now? "
                     "This can take several GB. [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            return problem
        if not pull_ollama_model(client.model):
            return f"downloading {client.model} failed"
        return check_ready(client)
    return problem


# --------------------------------------------------------------------------
# The wizard
# --------------------------------------------------------------------------

def run_wizard(ask: Callable[[str], str] = input,
               ask_secret: Callable[[str], str] = getpass.getpass) -> Optional[str]:
    """Interactive setup. Returns the chosen provider name, or None for offline mode."""
    status = detect()
    print("\nAI backend setup")
    print("================")
    print("The recommender works without AI (offline keyword mode). An AI backend lets it")
    print("understand free-form requests, check its own picks and explain them.\n")
    print(f"  1) Gemini (Google, needs an API key){'  - key already saved' if status['gemini_key'] else ''}")
    ollama_note = ("installed, server running" if status["ollama_running"]
                   else "installed" if status["ollama_installed"] else "not installed")
    print(f"  2) Ollama (local model, free, private)  - {ollama_note}")
    print(f"  3) llama.cpp server (local){'  - running' if status['llamacpp_running'] else ''}")
    print("  4) No AI: always use offline mode")
    choice = ask("\nChoose 1-4 [1]: ").strip() or "1"

    if choice == "1":
        return _setup_gemini(status, ask, ask_secret)
    if choice == "2":
        return _setup_ollama(status, ask)
    if choice == "3":
        return _setup_llamacpp(ask)
    write_env({"LLM_PROVIDER": "offline"})
    print("Saved: offline mode. Run --setup again any time to add an AI backend.")
    return None


def _setup_gemini(status: Dict, ask, ask_secret) -> Optional[str]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or ask("Use the saved Gemini key? [Y/n] ").strip().lower() in ("n", "no"):
        print("Create a free key at https://aistudio.google.com/apikey")
        key = ask_secret("Paste your Gemini API key (input is hidden): ").strip()
    if not key:
        print("No key entered; staying in offline mode.")
        return None
    model = ask(f"Gemini model [{llm.PROVIDERS['gemini'][1]}]: ").strip() or llm.PROVIDERS["gemini"][1]
    print("Checking the key...")
    error = gemini_key_works(key, model)
    if error:
        print(f"That didn't work ({error}). Nothing was saved.")
        return None
    write_env({"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": key, "GEMINI_MODEL": model})
    print("Saved to .env (git-ignored). Gemini is ready.")
    return "gemini"


def _setup_ollama(status: Dict, ask) -> Optional[str]:
    if not status["ollama_installed"]:
        print(OLLAMA_INSTALL_HINT)
        return None
    print("\nModels that work well (instruction-following with JSON output):")
    for number, (name, note) in enumerate(RECOMMENDED_OLLAMA_MODELS, start=1):
        have = "  [downloaded]" if _has_model(status["ollama_models"], name) else ""
        print(f"  {number}) {name}: {note}{have}")
    extra = [m for m in status["ollama_models"] if not any(_has_model([m], n) for n, _ in RECOMMENDED_OLLAMA_MODELS)]
    if extra:
        print(f"  Already downloaded: {', '.join(extra)} (models under ~3B parameters often fail the checks)")
    answer = ask("Choose 1-3 or type a model name [1]: ").strip() or "1"
    model = RECOMMENDED_OLLAMA_MODELS[int(answer) - 1][0] if answer in ("1", "2", "3") else answer

    write_env({"LLM_PROVIDER": "ollama", "LLM_MODEL": model, "LLM_BASE_URL": None})
    client = llm.OpenAICompatClient("ollama", model, llm.PROVIDERS["ollama"][0])
    problem = prepare_client(client, ask, interactive=True)
    if problem:
        print(f"Saved Ollama settings, but it isn't ready yet: {problem}")
        return "ollama"
    print(f"Saved to .env. Ollama is ready with {model}.")
    return "ollama"


def _setup_llamacpp(ask) -> Optional[str]:
    default = llm.PROVIDERS["llamacpp"][0]
    url = ask(f"llama-server URL [{default}]: ").strip() or default
    write_env({"LLM_PROVIDER": "llamacpp", "LLM_BASE_URL": url, "LLM_MODEL": None})
    if llamacpp_running(url):
        print("Saved to .env. The llama.cpp server is answering.")
    else:
        print("Saved to .env, but nothing answers at that URL yet. Start it with, for example:\n"
              "  llama-server -m path/to/model.gguf --port 8080")
    return "llamacpp"
