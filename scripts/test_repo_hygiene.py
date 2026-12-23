"""Release hygiene: no old names, no old layout and no Spanish outside the recognized data."""
import re
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THIS_FILE = Path(__file__).resolve().relative_to(ROOT).as_posix()

OLD_NAMES = re.compile(r"developper|fad-orchestrator|fad-sprint-orchestrator", re.I)  # covers full-auto-developper
PLUGIN_PREFIX = re.compile(r"(?<![\w<-])plugin/(scripts|skills|tests|commands|agents|schemas|templates|profiles)/")
MISSING_PATHS = re.compile(r"(?<![\w-])bootstrap/")  # the folder is not published
INTERNAL_CODES = re.compile(r"\b(?:O-)?S\d+-\d+\b")  # sprint task and observation ids
EXCLUDED_FOLDERS = ("docs/", "bootstrap/", "commands/")
SPANISH = re.compile(
    r"[áéíóúñ¿¡ÁÉÍÓÚÑ]|\b(el|los|las|para|que|una|debe|cuando|hasta|desde|sigue)\b", re.I
)

# Closed list: exact texts removed from a line before the Spanish check. Add only data that FAD
# must recognize, or test data; anything else is translated where it is written.
RECOGNIZED = (
    # Jira statuses and issue types
    "En Revisión",
    "En revisión",
    "Listo para revisión",
    "Listo para revision",
    "Pasar a revisión",
    "ERROR de producción",
    '"Documentación"',
    '"Épica"',
    # Headings of tickets and specs
    "Criterios de aceptación",
    "Decisiones técnicas",
    # Test data and examples: non-ASCII handling
    "`Niño`",  # branch slug normalization
    "`Niño Sprint Q1`",
    "`Café`",
    "¿Backend o apps?",  # po-choice question in a spec table
    "¿X?",
    r"no se pudo: \'año\'",  # run.log encoding round trip
    "no se pudo: 'año'",
    '"detail":"año"',
    '== "año"',
    # Author
    "José R. Pérez Sandó",
    "José Rolando Pérez Sandó",
)


def repo_files():
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    files = [f for f in out.split("\0") if f]
    assert files, f"git ls-files returned nothing in {ROOT}: the guards would pass empty"
    return files


def text_files():
    """Yield (path, text) for every text file of the repository except this one."""
    for name in repo_files():
        path = ROOT / name
        if name == THIS_FILE or not path.is_file():  # not a file: deleted and not yet committed
            continue
        data = path.read_bytes()
        if b"\0" in data:  # binary
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise AssertionError(f"{name}: not UTF-8 ({error})") from None
        yield name, text


def matching_lines(name, text, pattern, ignore=()):
    found = []
    text = unicodedata.normalize("NFC", text)
    for number, line in enumerate(text.split("\n"), 1):
        rest = line
        for phrase in ignore:
            rest = rest.replace(phrase, " ")
        if pattern.search(rest):
            found.append(f"{name}:{number}: {line.strip()}")
    return found


def old_names(name, text):
    return matching_lines(name, text, OLD_NAMES)


def plugin_prefix_paths(name, text):
    return matching_lines(name, text, PLUGIN_PREFIX)


def missing_paths(name, text):
    return matching_lines(name, text, MISSING_PATHS)


def internal_codes(name, text):
    return matching_lines(name, text, INTERNAL_CODES)


def spanish(name, text):
    return matching_lines(name, text, SPANISH, RECOGNIZED)


def excluded(names):
    return [n for n in names if n.startswith(EXCLUDED_FOLDERS)]


def report(check):
    findings = [f for name, text in text_files() for f in check(name, text)]
    assert not findings, f"{len(findings)} finding(s):\n" + "\n".join(findings)


def test_no_old_names():
    report(old_names)


def test_no_plugin_prefix_paths():
    report(plugin_prefix_paths)


def test_no_references_to_missing_folders():
    report(missing_paths)


def test_no_internal_codes():
    report(internal_codes)


def test_no_excluded_folders():
    assert excluded(repo_files()) == []


def test_definition_is_english():
    report(spanish)


def test_guards_catch_violations():
    for name in ("full-auto-developper", "Developper", "fad-orchestrator", "fad-sprint-orchestrator"):
        assert len(old_names("x.md", f"run {name} now")) == 1, name
    assert len(plugin_prefix_paths("x.md", "python plugin/scripts/x.py")) == 1
    assert plugin_prefix_paths("x.md", "<plugin/scripts/x.py my-plugin/scripts/x.py") == []
    assert len(missing_paths("x.md", "see `bootstrap/templates/ci.yml`")) == 1
    assert missing_paths("x.md", "`@ng-bootstrap/ng-bootstrap`, the graph bootstrap") == []
    for code in ("S15-3", "O-S15-24"):
        assert len(internal_codes("x.py", f"def test_x():  # {code} T5")) == 1, code
    assert internal_codes("x.py", 'PROJ-1 EXAMPLE-1 PROJS-15 K-1 "S1" E2E-3') == []
    assert spanish("x.md", "ok\nel ticket debe cerrarse") == ["x.md:2: el ticket debe cerrarse"]
    assert len(spanish("x.md", "revisión")) == 1
    assert len(spanish("x.md", "revisio\u0301n")) == 1
    assert spanish("x.md", "move it to En Revisión") == []
    assert excluded(["docs/a.md", "bootstrap/b", "commands/c.md", "skills/docs/d.md"]) == [
        "docs/a.md", "bootstrap/b", "commands/c.md"]
