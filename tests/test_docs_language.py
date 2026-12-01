"""Documentation and comments are English; the localized runtime layer is the exception.

spec: documentation-language "Repository documentation is English", "Code comments and
docstrings are English", "Declared localization layer is exempt and unchanged".

Two scans, deliberately different:

* documentation — every Cyrillic character in the files a reader reads, minus an explicit and
  commented exemption list (the only legitimate non-English content left);
* Python sources — only COMMENT tokens and docstrings, so the bilingual output strings and the
  vocabulary that recognizes Russian replies (which must stay) are never flagged.

Archived changes under `openspec/changes/archive/` are a historical record and are not scanned.
"""
import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPECS = ROOT / "openspec" / "specs"
CYRILLIC = re.compile(r"[\u0400-\u04FF]")
GUILLEMETS = re.compile("[«»]")

# Files whose whole text is documentation and must be English.
DOCUMENTED = (
    "README.md",
    "DECISIONS.md",
    "LIVE_CHECKS.md",
    "pyproject.toml",
    "openspec/config.yaml",
    "packaging/app-portage/aimerge/aimerge-9999.ebuild",
    "packaging/aimerge.json.default",
)
DOCUMENTED_GLOBS = (("openspec/specs", "*/spec.md"), ("prompts", "rules/*.md"))

# The only Cyrillic allowed in documentation, each entry a regular expression with its reason.
# Anything not matched here fails: adding an exemption is a deliberate act, reviewed like a
# code change. The rule it implements (spec: documentation-language "Repository documentation
# is English") permits only proper names and quoted strings of the declared bilingual layer
# that the documentation exists to describe — never Russian prose.
DOCUMENTED_EXEMPT: dict[str, tuple[str, ...]] = {
    # README.md:179-186 — the tier table's "localized label" column: it shows what an operator
    # reads at `language: ru`, which is the whole point of the column.
    "README.md": (
        r'^\| \d \| `[a-z]+` \| "[^"]*" \|',
        # README: the two examples of operator input the tier parser accepts (a localized
        # tier label, a localized ordinal reference) — quoted runtime data, not prose.
        r"^the number \(",
        r"^- free text is understood as a tier \(",
    ),
    # A person's name has no Latin form here.
    "packaging/app-portage/aimerge/metadata.xml": (r"^\s*<name>",),
}

ANCHOR_RE = re.compile(r'spec:\s*([a-z0-9-]+)\s+"([^"]{4,90})"')


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _doc_files() -> list[Path]:
    files = [ROOT / name for name in DOCUMENTED]
    files.append(ROOT / "packaging" / "app-portage" / "aimerge" / "metadata.xml")
    for directory, pattern in DOCUMENTED_GLOBS:
        files += sorted((ROOT / directory).glob(pattern))
    return [path for path in files if path.exists()]


def _python_files() -> list[Path]:
    return sorted((ROOT / "src" / "aimerge").glob("*.py")) + sorted((ROOT / "tests").glob("*.py"))


def _docstring_lines(text: str) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if not body or not isinstance(body[0], ast.Expr):
            continue
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            lines.update(range(value.lineno, value.end_lineno + 1))
    return lines


def _comment_and_docstring_lines(path: Path) -> list[str]:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    docs = _docstring_lines(text)
    found: list[str] = []
    for token in tokenize.tokenize(io.BytesIO(raw).readline):
        if token.type == tokenize.COMMENT and token.start[0] not in docs:
            found.append(f"{path.relative_to(ROOT)}:{token.start[0]}: {token.string}")
    for number, line in enumerate(text.splitlines(), 1):
        if number in docs and line.strip():
            found.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    return found


def _requirement_titles() -> dict[str, set[str]]:
    """Titles of the main specs plus the requirements the in-flight changes introduce."""
    titles: dict[str, set[str]] = {}
    root = SPECS.parent
    for pattern in ("specs/*/spec.md", "changes/*/specs/*/spec.md"):
        for path in sorted(root.glob(pattern)):
            capability = path.parent.name
            found = {
                line[len("### Requirement: "):].strip()
                for line in _lines(path) if line.startswith("### Requirement: ")
            }
            titles.setdefault(capability, set()).update(found)
    return titles


@pytest.mark.skipif(not _doc_files(), reason="documentation is not shipped with this tree")
def test_documentation_has_no_russian_prose():
    offenders: list[str] = []
    for path in _doc_files():
        relative = str(path.relative_to(ROOT))
        allowed = [re.compile(pattern) for pattern in DOCUMENTED_EXEMPT.get(relative, ())]
        for number, line in enumerate(_lines(path), 1):
            if not CYRILLIC.search(line) and not GUILLEMETS.search(line):
                continue
            if any(pattern.search(line) for pattern in allowed):
                continue
            offenders.append(f"{relative}:{number}: {line.strip()[:90]}")
    assert not offenders, "non-English text in documentation:\n" + "\n".join(offenders)


def test_code_comments_and_docstrings_are_english():
    offenders = [
        line for path in _python_files()
        for line in _comment_and_docstring_lines(path)
        if CYRILLIC.search(line) or GUILLEMETS.search(line)
    ]
    assert not offenders, "non-English comment or docstring:\n" + "\n".join(offenders)


@pytest.mark.skipif(not SPECS.is_dir(), reason="specifications are not shipped with this tree")
def test_spec_anchors_point_at_existing_english_requirements():
    """An anchor is only worth having if the requirement it names actually exists."""
    titles = _requirement_titles()
    assert titles, "no capability specs found to check anchors against"
    broken: list[str] = []
    for path in _python_files():
        for line in _comment_and_docstring_lines(path):
            for capability, title in ANCHOR_RE.findall(line):
                if capability not in titles:
                    broken.append(f"{line} — unknown capability {capability!r}")
                elif title not in titles[capability]:
                    broken.append(f"{line} — no requirement {title!r} in {capability}")
    assert not broken, "dangling specification anchors:\n" + "\n".join(broken)


def test_the_localization_layer_survives():
    """spec: documentation-language "Declared localization layer is exempt and unchanged".

    The English transition must not have translated the bilingual output or the vocabulary that
    understands Russian replies; their presence is the regression check.
    """
    tiers = (ROOT / "src" / "aimerge" / "tiers.py").read_text(encoding="utf-8")
    plan = (ROOT / "src" / "aimerge" / "plan.py").read_text(encoding="utf-8")
    consent = (ROOT / "src" / "aimerge" / "consent.py").read_text(encoding="utf-8")
    assert '"Russian": {' in tiers and '"загрузочный"' in tiers, "localized tier labels lost"
    assert '"Russian": {' in plan and '"довольно"' in plan, "localized budget wording lost"
    assert re.search(r"_STOP_WORDS[\s\S]{0,400}?хватит", plan), "Russian stop words lost"
    assert "уровн" in consent, "Russian reply triggers lost"


def test_service_console_strings_are_english():
    """spec: console-output "Service console text is English"."""
    tiers = (ROOT / "src" / "aimerge" / "tiers.py").read_text(encoding="utf-8")
    triage = (ROOT / "src" / "aimerge" / "triage.py").read_text(encoding="utf-8")
    assert 'ANSWER_BANNER = "\\n[capped; full text: {path}]"' in tiers
    assert "[capped; full text: {path}]" in triage
    assert "is not a supported form" in tiers and "cat/pkg" in tiers
