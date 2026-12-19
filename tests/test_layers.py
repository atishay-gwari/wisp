# tests/test_layers.py — enforces which layer may import which, and the 3-line header on every module.
# If a test here fails, the message names the file, the bad import and the rule; fix the import.
"""Layer rules (see docs/UPGRADE_PLAN.md, Phase 4.5 R5).

Imports are parsed with `ast` (top-level AND function-level), relative imports are resolved, and
`from pkg import name` counts as an import of `pkg.name` when that is a module.
"""
import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["ai", "a11y", "core", "context", "executor", "tools", "ui", "wisp_platform"]
WISP_TOPS = set(PACKAGES) | {"main", "config"}


def _module_files():
    files = [p for pkg in PACKAGES for p in sorted((ROOT / pkg).glob("*.py"))]
    return files + [ROOT / "main.py", ROOT / "config.py"]


FILES = _module_files()


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _dotted(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _is_module(name: str) -> bool:
    base = ROOT.joinpath(*name.split("."))
    return base.with_suffix(".py").exists() or (base / "__init__.py").exists()


def _imports(path: Path):
    """Yield (lineno, absolute dotted module) for every import in the file, at any depth."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg_parts = _dotted(path).split(".")
    if path.name != "__init__.py":
        pkg_parts = pkg_parts[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                base = ".".join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            for alias in node.names:
                sub = f"{base}.{alias.name}" if base else alias.name
                yield node.lineno, sub if _is_module(sub) else base


def _top(module: str) -> str:
    return module.split(".")[0]


def _windll_uses(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "windll"]


def _violations(rule: str, sources, is_bad, files=FILES):
    out = []
    for path in files:
        rel = _rel(path)
        if not sources(rel):
            continue
        for lineno, mod in _imports(path):
            if is_bad(mod):
                out.append(f"{rel}:{lineno} imports '{mod}' — breaks rule: {rule}")
    return out


def _in(*prefixes):
    return lambda rel: any(rel.startswith(p + "/") for p in prefixes)


def _is_or_under(mod: str, *names: str) -> bool:
    return any(mod == n or mod.startswith(n + ".") for n in names)


def _assert_clean(found):
    assert not found, "\n" + "\n".join(found)


def test_rule1_wisp_platform_imports_only_config():
    rule = "wisp_platform/ may import nothing from Wisp except `config` (and itself)"
    bad = lambda m: _top(m) in WISP_TOPS and _top(m) not in ("config", "wisp_platform")
    _assert_clean(_violations(rule, _in("wisp_platform"), bad))


def test_rule2_ai_tools_is_stdlib_only():
    rule = "ai/tools.py is the shared tool table: stdlib imports only"
    bad = lambda m: _top(m) not in sys.stdlib_module_names
    _assert_clean(_violations(rule, lambda r: r == "ai/tools.py", bad))


def test_rule3_lower_layers_never_import_upper_layers():
    rule = "core/, context/, tools/, a11y/ must not import ui/, executor/, ai.loop or main"
    bad = lambda m: _top(m) in ("ui", "executor", "main") or _is_or_under(m, "ai.loop")
    _assert_clean(_violations(rule, _in("core", "context", "tools", "a11y"), bad))


def test_rule4_ui_stays_pure_presentation():
    rule = "ui/ must not import executor/, ai/ (except ai.tools), a11y/, tools/ or main"
    bad = lambda m: (_top(m) in ("executor", "a11y", "tools", "main")
                     or (_top(m) == "ai" and m != "ai.tools"))
    _assert_clean(_violations(rule, _in("ui"), bad))


def test_rule5_ai_talks_to_ui_only_through_callbacks():
    rule = "ai/ must not import ui/, executor/ or main (use callbacks instead)"
    bad = lambda m: _top(m) in ("ui", "executor", "main")
    _assert_clean(_violations(rule, _in("ai"), bad))


def test_rule6_executor_never_imports_main():
    rule = "executor/ must not import main"
    _assert_clean(_violations(rule, _in("executor"), lambda m: _top(m) == "main"))


# Today's complete set of modules allowed to touch Windows-only APIs. Do not widen it:
# new Windows code goes behind wisp_platform/windows.py. (a11y/provider.py and
# context/detector.py reach Windows only through `wisp_platform.plat`, so they are not listed.)
WINDOWS_ALLOWED = {"wisp_platform/windows.py", "wisp_platform/win_acrylic.py", "tools/uia.py"}
_WINDOWS_TOPS = ("pywinauto", "psutil", "pywin32", "win32api", "win32con", "win32gui",
                 "win32process", "win32com", "win32clipboard", "pythoncom", "pywintypes")


def test_rule7_windows_apis_only_in_allowed_modules():
    rule = ("pywinauto / win32* / psutil / ctypes.windll only in "
            + ", ".join(sorted(WINDOWS_ALLOWED)))
    found = []
    for path in FILES:
        rel = _rel(path)
        if rel in WINDOWS_ALLOWED:
            continue
        for lineno, mod in _imports(path):
            if _top(mod) in _WINDOWS_TOPS:
                found.append(f"{rel}:{lineno} imports '{mod}' — breaks rule: {rule}")
        for lineno in _windll_uses(path):
            found.append(f"{rel}:{lineno} uses ctypes.windll — breaks rule: {rule}")
    _assert_clean(found)


def test_rule7_allowed_set_has_no_dead_entries():
    """Keep WINDOWS_ALLOWED honest: every listed module must really use a Windows API."""
    for rel in sorted(WINDOWS_ALLOWED):
        path = ROOT / rel
        uses = any(_top(m) in _WINDOWS_TOPS for _, m in _imports(path)) or _windll_uses(path)
        assert uses, f"{rel} is in WINDOWS_ALLOWED but uses no Windows API — remove it from the list"


_MAC_TOPS = ("AppKit", "Quartz", "objc", "ApplicationServices", "Foundation", "Cocoa")


def test_rule8_macos_apis_only_in_wisp_platform_mac():
    rule = "AppKit / Quartz / objc / ApplicationServices only in wisp_platform/mac.py"
    found = []
    for path in FILES:
        rel = _rel(path)
        if rel == "wisp_platform/mac.py":
            continue
        for lineno, mod in _imports(path):
            if _top(mod) in _MAC_TOPS:
                found.append(f"{rel}:{lineno} imports '{mod}' — breaks rule: {rule}")
    _assert_clean(found)


def test_rule8_mac_module_has_no_windows_apis():
    path = ROOT / "wisp_platform/mac.py"
    bad = [m for _, m in _imports(path) if _top(m) in _WINDOWS_TOPS]
    assert not bad and not _windll_uses(path), f"mac.py must not use Windows APIs: {bad}"


# Non-empty package __init__ files keep their existing one-line comment/docstring.
_INIT_EXEMPT = {"a11y/__init__.py", "ui/__init__.py", "wisp_platform/__init__.py"}


@pytest.mark.parametrize("path", [p for p in FILES if _rel(p) not in _INIT_EXEMPT], ids=_rel)
def test_module_starts_with_its_own_path_header(path):
    rel = _rel(path)
    first = path.read_text(encoding="utf-8").splitlines()[0] if path.stat().st_size else ""
    assert first.startswith(f"# {rel} — "), (
        f"{rel}: line 1 must start with '# {rel} — <what it does>' "
        f"(stale path after a move? got: {first!r})")
