"""Mechanical checks for the rewritten packages' naming, comments and inheritance rules."""

import ast
import importlib.util
import io
import re
import sys
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOTS = (
    ROOT / "sandbox/src",
    ROOT / "sandbox/image/lib",
    ROOT,
)
FILES = (
    ROOT / "pcctl/activity.py",
    ROOT / "pcctl/configuration.py",
    ROOT / "pcctl/configuration_values.py",
    ROOT / "pcctl/hook.py",
    ROOT / "pcctl/agent.py",
    ROOT / "pcctl/client.py",
    ROOT / "pcctl/keys.py",
    ROOT / "pcctl/shell.py",
    ROOT / "pcctl/videos.py",
    *(ROOT / "pcctl/agents").rglob("*.py"),
    *(ROOT / "pcctl/journal").rglob("*.py"),
    *(ROOT / "pcctl/mcp").rglob("*.py"),
    *(ROOT / "pcctl/gateway").rglob("*.py"),
    *(ROOT / "pcctl/tasks").rglob("*.py"),
    *(ROOT / "pcctl/taskview").rglob("*.py"),
    *(ROOT / "pcctl/sessionlog").rglob("*.py"),
    *(ROOT / "sandbox/src/sandboxctl").rglob("*.py"),
    *(ROOT / "sandbox/image/lib/sandboxd").rglob("*.py"),
    *(p for p in (ROOT / "sandbox/image/bin").glob("sandbox-*") if p.name != "sandbox-run"),
    ROOT / "sandbox/sandboxctl",
)


def module_name(path):
    for root in PACKAGE_ROOTS:
        if path.is_relative_to(root) and (root != ROOT or path.is_relative_to(ROOT / "pcctl")):
            parts = path.relative_to(root).with_suffix("").parts
            return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    return f"launchers.{path.name}"


def load_modules():
    return {module_name(path): (path, ast.parse(path.read_text(), filename=str(path))) for path in FILES}


def imports_for(module, path, tree):
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    imports = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            origin = node.module or ""
            if node.level:
                origin = importlib.util.resolve_name("." * node.level + origin, package)
            for alias in node.names:
                imports[alias.asname or alias.name] = f"{origin}.{alias.name}"
    return imports


def resolve_base(base, module, imports):
    if isinstance(base, ast.Subscript):
        base = base.value
    if isinstance(base, ast.Name):
        return imports.get(base.id, f"{module}.{base.id}")
    if isinstance(base, ast.Attribute):
        prefix = resolve_base(base.value, module, imports)
        return f"{prefix}.{base.attr}"
    return ""


def class_index(modules):
    classes = {}
    aliases = {}
    for module, (path, tree) in modules.items():
        imports = imports_for(module, path, tree)
        aliases.update({f"{module}.{name}": target for name, target in imports.items()})
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes[f"{module}.{node.name}"] = [resolve_base(base, module, imports) for base in node.bases]
    while True:
        additions = {alias: [target] for alias, target in aliases.items() if alias not in classes and target in classes}
        if not additions:
            return classes
        classes.update(additions)


def permitted_base(base, classes, seen=None):
    seen = set() if seen is None else seen
    if base in seen:
        return False
    if base.split(".")[0] in sys.stdlib_module_names:
        return True
    if base not in classes and base.rsplit(".", 1)[-1] in {"Exception", "BaseException", "Enum", "IntEnum", "StrEnum"}:
        return True
    return any(permitted_base(parent, classes, seen | {base}) for parent in classes.get(base, ()))


def defined_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.lineno, node.name
        elif isinstance(node, ast.arg):
            yield node.lineno, node.arg
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            yield node.lineno, node.id
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            yield node.lineno, node.attr
        elif isinstance(node, ast.alias):
            yield node.lineno, node.asname or node.name.split(".")[0]
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            yield node.lineno, node.name
        elif isinstance(node, ast.MatchMapping) and node.rest:
            yield node.lineno, node.rest
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                yield node.lineno, name


def naming_errors(tree):
    for lineno, name in defined_names(tree):
        if name.startswith("_") and not (name.startswith("__") and name.endswith("__")):
            yield lineno, f"§8 leading underscore in {name!r}"


def comment_errors(source, tree):
    comments = {}
    code_lines = set()
    ignored_tokens = {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            if not (token.start == (1, 0) and token.string.startswith("#!")):
                comments[token.start[0]] = token.string[1:].strip()
        elif token.type not in ignored_tokens:
            code_lines.update(range(token.start[0], token.end[0] + 1))
    for lineno, comment in comments.items():
        if lineno - 1 in comments:
            yield lineno, "§9 consecutive comment lines"
        if not any(char.isalnum() for char in comment):
            yield lineno, "§9 punctuation-only comment"
        if "TODO" in comment and not re.search(r"\bTODO:\s*.+\b(?:when|once|after|until|if|unless)\b\s+\S", comment):
            yield lineno, "§9 TODO without a closing condition"
    if len(comments) > len(code_lines) / 10 + 3:
        yield 1, f"§9 comment density: {len(comments)} comments for {len(code_lines)} code lines"
    docstring = ast.get_docstring(tree, clean=False)
    if docstring is None:
        yield 1, "§9 missing module docstring"
    elif "\n" in docstring or tree.body[0].lineno != tree.body[0].end_lineno:
        yield tree.body[0].lineno, "§9 multiline module docstring"


class TestRules(unittest.TestCase):
    def test_rewritten_packages(self):
        modules = load_modules()
        classes = class_index(modules)
        failures = []
        for module, (path, tree) in modules.items():
            errors = list(naming_errors(tree)) + list(comment_errors(path.read_text(), tree))
            imports = imports_for(module, path, tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                for base_node in node.bases:
                    base = resolve_base(base_node, module, imports)
                    if (
                        base in classes
                        and base.split(".")[0] == module.split(".")[0]
                        and not permitted_base(base, classes)
                    ):
                        errors.append((node.lineno, f"§2 class {node.name} inherits package class {base}"))
            failures.extend(f"{path.relative_to(ROOT)}:{line}: {message}" for line, message in errors)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_naming_checker(self):
        tree = ast.parse("import os as _os\nclass _Class:\n def f(self, _arg):\n  self._field = _ = 0\n")
        self.assertEqual(len(list(naming_errors(tree))), 5)
        self.assertEqual(list(naming_errors(ast.parse("def __init__(self):\n self.field = 0\n"))), [])

    def test_comment_checker(self):
        source = '"""Module.\nAnother line."""\n# ----\n# TODO: someday\nvalue = 1\n'
        errors = [message for line, message in comment_errors(source, ast.parse(source))]
        self.assertTrue(any("multiline" in message for message in errors))
        self.assertTrue(any("punctuation-only" in message for message in errors))
        self.assertTrue(any("consecutive" in message for message in errors))
        self.assertTrue(any("closing condition" in message for message in errors))

    def test_inheritance_checker(self):
        modules = {
            "package.base": (Path("base.py"), ast.parse("class Context: pass\n")),
            "package": (Path("__init__.py"), ast.parse("from .base import Context as State")),
            "package.child": (
                Path("child.py"),
                ast.parse("from . import State\nclass Worker(State): pass"),
            ),
            "package.handler": (
                Path("handler.py"),
                ast.parse(
                    "from http.server import BaseHTTPRequestHandler\nclass Handler(BaseHTTPRequestHandler): pass"
                ),
            ),
        }
        classes = class_index(modules)
        self.assertEqual(classes["package.child.Worker"], ["package.State"])
        self.assertFalse(permitted_base("package.State", classes))
        self.assertFalse(permitted_base("package.base.Context", classes))
        self.assertTrue(permitted_base("package.handler.Handler", classes))


if __name__ == "__main__":
    unittest.main()
