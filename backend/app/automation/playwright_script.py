"""Playwright scripts of tests: written by the AI, read here, and never executed as code.

`read_script` parses a script without running any of it and translates each line into a step
(`FrontendActionStep`). It knows a fixed list of Playwright commands; anything else (loops, files, other
modules, own functions) raises ScriptError. The steps then run through FrontendExecutor like all others.
`write_script` does the opposite. What it writes always reads back as exactly the same steps.
"""

import ast
import json
import re
from typing import Any

from pydantic import ValidationError

from app.schemas.test_generation import FrontendActionStep

MAX_LENGTH = 20_000
_MODULES = {"re", "playwright.sync_api", "webtester"}
# Names a script can use without giving them a value. The real login is filled in while the test runs.
_NAMES = {"BASE_URL": "", "USERNAME": "{{AUTH_USERNAME}}", "PASSWORD": "{{AUTH_PASSWORD}}", "UNIQUE": "{{UNIQUE}}"}
_TOKENS = {token: name for name, token in _NAMES.items() if token}
_TOKEN_RE = re.compile("(" + "|".join(re.escape(t) for t in _TOKENS) + ")")

_FINDERS = {
    "locator": "selector", "get_by_label": "label", "get_by_placeholder": "placeholder",
    "get_by_test_id": "test_id", "get_by_text": "text",
}
# Playwright's name of a command: our action, and the field its argument belongs to.
_COMMANDS: dict[str, tuple[str, str | None]] = {
    "click": ("click", None), "dblclick": ("double_click", None), "fill": ("fill", "value"),
    "press_sequentially": ("type", "value"), "type": ("type", "value"), "clear": ("clear", None),
    "select_option": ("select", "value"), "check": ("check", None), "uncheck": ("uncheck", None),
    "hover": ("hover", None), "focus": ("focus", None), "press": ("press", "value"),
    "wait_for": ("wait_for_selector", None), "set_input_files": ("upload_file", "file_path"),
}
_CHECKS: dict[str, tuple[str, str | None]] = {
    "to_be_visible": ("assert_visible", None), "to_be_hidden": ("assert_hidden", None),
    "not_to_be_visible": ("assert_hidden", None), "to_be_enabled": ("assert_enabled", None),
    "to_be_disabled": ("assert_disabled", None), "to_be_checked": ("assert_checked", None),
    "to_contain_text": ("assert_text", "expected_text"), "to_have_text": ("assert_text", "expected_text"),
    "to_have_count": ("assert_element_count", "expected_count"),
}
_PAGE_CHECKS = {"to_have_url": ("assert_url", "url"), "to_have_title": ("assert_title", "expected_text")}
# Our own commands, for what Playwright has no single command for.
_HELPERS = {"toggle": "toggle", "restore_value": "restore_value", "expect_kept_value": "assert_value"}
_IGNORED = {"wait_for_load_state", "wait_for_timeout"}  # every step waits by itself


class ScriptError(ValueError):
    """The script holds something that is not one of the known commands."""


def _fail(node: ast.AST, why: str) -> ScriptError:
    return ScriptError(f"Line {getattr(node, 'lineno', '?')}: {why}")


class _Locator(dict):
    """The fields of a step that say which element is meant."""


class _Page:
    pass


class _Reader:
    def __init__(self) -> None:
        self.names: dict[str, Any] = {**_NAMES, "page": _Page()}
        self.steps: list[dict[str, Any]] = []

    # --- Values ---

    def value(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, (str, int, float, bool))):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in self.names:
                raise _fail(node, f"the name '{node.id}' is not known here.")
            return self.names[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.value(node.left), self.value(node.right)
            if isinstance(left, str) and isinstance(right, str):
                return left + right
        if isinstance(node, ast.JoinedStr):
            return "".join(str(self.value(part)) for part in node.values)
        if isinstance(node, ast.FormattedValue) and node.conversion == -1 and node.format_spec is None:
            value = self.value(node.value)
            if isinstance(value, (str, int)):
                return str(value)
        if isinstance(node, ast.List):
            return [self.value(item) for item in node.elts]
        if isinstance(node, ast.Attribute) and node.attr == "first":
            found = self.value(node.value)
            if isinstance(found, _Locator):
                return found  # the tool picks the visible one by itself
        if isinstance(node, ast.Call):
            return self.call_value(node)
        raise _fail(node, "this expression cannot be used in a test script.")

    def call_value(self, node: ast.Call) -> Any:
        func = node.func
        if not isinstance(func, ast.Attribute):
            raise _fail(node, "only Playwright commands can be called.")
        if isinstance(func.value, ast.Name) and func.value.id == "re" and func.attr in ("compile", "escape"):
            if len(node.args) != 1 or (func.attr == "escape" and node.keywords):
                raise _fail(node, "re is only for a plain text to look for.")
            plain = self.value(node.args[0])
            escaped = isinstance(node.args[0], ast.Call)
            if not isinstance(plain, str) or (func.attr == "compile" and not escaped and re.search(r"[\\^$*+?()\[\]{}|]", plain)):
                raise _fail(node, "only a plain text can be looked for, not a pattern.")
            return plain
        owner = self.value(func.value)
        args = [self.value(a) for a in node.args]
        named = self.keywords(node)
        if isinstance(owner, _Page) or (isinstance(owner, _Locator) and set(owner) == {"frame_selector"}):
            base = _Locator(owner) if isinstance(owner, _Locator) else _Locator()
            if func.attr == "frame_locator" and not base and len(args) == 1 and not named:
                return _Locator(frame_selector=args[0])
            if func.attr == "get_by_role" and len(args) == 1 and set(named) <= {"name", "exact"}:
                return _Locator(base, role=args[0], **({"accessible_name": named["name"]} if named.get("name") else {}))
            if func.attr in _FINDERS and len(args) == 1 and set(named) <= {"exact"}:
                return _Locator(base, **{_FINDERS[func.attr]: args[0]})
        if isinstance(owner, _Locator) and len(args) == 1 and not named:
            if func.attr == "describe" and isinstance(args[0], str):
                return _Locator(owner, target_description=args[0])
            if func.attr == "or_" and isinstance(args[0], _Locator) and set(args[0]) == {"selector"}:
                others = [*owner.get("alternative_selectors", []), args[0]["selector"]]
                return _Locator(owner, alternative_selectors=others)
        raise _fail(node, f"'{func.attr}' cannot be used here to find an element.")

    def keywords(self, node: ast.Call) -> dict[str, Any]:
        if any(k.arg is None for k in node.keywords):
            raise _fail(node, "** cannot be used in a test script.")
        return {str(k.arg): self.value(k.value) for k in node.keywords}

    # --- Lines ---

    def add(self, node: ast.AST, action: str, fields: dict[str, Any], named: dict[str, Any] | None = None) -> None:
        named = dict(named or {})
        if named.get("timeout") is not None:
            fields = {**fields, "timeout_ms": named.pop("timeout")}
        if named:
            raise _fail(node, f"the option '{next(iter(named))}' is not supported.")
        try:
            step = FrontendActionStep.model_validate({"action": action, **fields})
        except ValidationError as exc:
            first = exc.errors()[0]
            raise _fail(node, f"{'.'.join(map(str, first['loc'])) or action}: {first['msg']}") from exc
        self.steps.append(step.model_dump(exclude_none=True, exclude_defaults=False))

    def line(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            return
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            value = self.value(node.value)
            if name in _NAMES or name in ("page", "expect", "re", "step", *_HELPERS):
                if name == "BASE_URL":
                    return  # the address is that of the project
                raise _fail(node, f"'{name}' has a fixed meaning and cannot be changed.")
            self.names[name] = value
            return
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            raise _fail(node, "only one Playwright command per line is allowed: no loops, conditions, imports or own functions.")
        self.command(node.value)

    def command(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name):
            args, named = [self.value(a) for a in node.args], self.keywords(node)
            if func.id in _HELPERS and len(args) == 1 and isinstance(args[0], _Locator):
                self.add(node, _HELPERS[func.id], args[0], named)
            elif func.id == "check_responsive" and len(args) == 2 and not named:
                self.add(node, "check_responsive", {"viewport_width": args[0], "viewport_height": args[1]})
            elif func.id == "step" and len(args) == 1 and set(named) <= set(FrontendActionStep.model_fields) - {"action"}:
                self.add(node, str(args[0]), named)
            else:
                raise _fail(node, f"'{func.id}' is not a command of a test script.")
            return
        if not isinstance(func, ast.Attribute):
            raise _fail(node, "this is not a Playwright command.")
        if isinstance(func.value, ast.Call) and isinstance(func.value.func, ast.Name) and func.value.func.id == "expect":
            self.check(node, func.attr, func.value)
            return
        owner, args, named = self.value(func.value), [self.value(a) for a in node.args], self.keywords(node)
        if isinstance(owner, _Page):
            if func.attr == "goto" and len(args) == 1:
                named.pop("wait_until", None)
                self.add(node, "navigate", {"url": args[0]}, named)
                return
            if func.attr in _IGNORED:
                return
            if func.attr in _COMMANDS and args and isinstance(args[0], str):  # page.click("#save")
                owner, args = _Locator(selector=args[0]), args[1:]
        if not isinstance(owner, _Locator) or func.attr not in _COMMANDS:
            raise _fail(node, f"the command '{func.attr}' is not supported.")
        action, field = _COMMANDS[func.attr]
        if func.attr == "select_option" and not args:
            args = [v for v in (named.pop("label", None), named.pop("value", None)) if v is not None]
        if func.attr == "wait_for" and named.pop("state", "visible") != "visible":
            raise _fail(node, "wait_for can only wait until the element is visible.")
        if len(args) != (1 if field else 0):
            raise _fail(node, f"'{func.attr}' needs {'one value' if field else 'no value'}.")
        self.add(node, action, {**owner, **({field: args[0]} if field else {})}, named)

    def check(self, node: ast.Call, name: str, expected: ast.Call) -> None:
        if len(expected.args) != 1 or expected.keywords:
            raise _fail(node, "expect needs exactly one element or the page.")
        subject, args, named = self.value(expected.args[0]), [self.value(a) for a in node.args], self.keywords(node)
        if name == "to_have_attribute" and isinstance(subject, _Locator) and len(args) == 2:
            self.add(node, "assert_attribute", {**subject, "attribute": args[0], "value": args[1]}, named)
            return
        known = _PAGE_CHECKS if isinstance(subject, _Page) else _CHECKS if isinstance(subject, _Locator) else {}
        if name not in known:
            raise _fail(node, f"the check '{name}' is not supported here.")
        action, field = known[name]
        if len(args) != (1 if field else 0):
            raise _fail(node, f"'{name}' needs {'one value' if field else 'no value'}.")
        self.add(node, action, {**(subject if isinstance(subject, _Locator) else {}), **({field: args[0]} if field else {})}, named)


def read_script(script: str) -> list[dict[str, Any]]:
    """The steps of a script. Nothing in it is executed."""
    if len(script) > MAX_LENGTH:
        raise ScriptError(f"The script is longer than {MAX_LENGTH} characters.")
    try:
        body = ast.parse(script).body
        reader = _Reader()
        functions = 0
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [str(node.module)]
                if any(m not in _MODULES for m in modules) or any(a.asname for a in node.names):
                    raise _fail(node, f"'{modules[0]}' cannot be imported in a test script.")
            elif isinstance(node, ast.FunctionDef):
                functions += 1
                if functions > 1 or node.decorator_list or [a.arg for a in node.args.args] != ["page"] or node.args.defaults:
                    raise _fail(node, "a test script has one function, and it takes only 'page'.")
                for line in node.body:
                    reader.line(line)
            else:
                reader.line(node)
    except SyntaxError as exc:
        raise ScriptError(f"Line {exc.lineno or '?'}: this is not valid Python ({exc.msg}).") from exc
    except (RecursionError, MemoryError, ValueError) as exc:
        if isinstance(exc, ScriptError):
            raise
        raise ScriptError("The script cannot be read.") from exc
    if not reader.steps:
        raise ScriptError("The script has no command.")
    return reader.steps


# --- The other way round ---------------------------------------------------------------------------

def _py(value: Any) -> str:
    if not isinstance(value, str):
        return repr(value)
    if value in _TOKENS:
        return _TOKENS[value]
    if not _TOKEN_RE.search(value):
        return json.dumps(value, ensure_ascii=False)
    parts = []
    for part in _TOKEN_RE.split(value):
        parts.append(
            "{" + _TOKENS[part] + "}" if part in _TOKENS
            else json.dumps(part, ensure_ascii=False)[1:-1].replace("{", "{{").replace("}", "}}")
        )
    return 'f"' + "".join(parts) + '"'


def _address(url: str) -> str:
    return f"BASE_URL + {_py(url)}" if url.startswith("/") else _py(url)


def _find(step: dict[str, Any]) -> str:
    text = "page"
    if step.get("frame_selector"):
        text += f".frame_locator({_py(step['frame_selector'])})"
    if step.get("role"):
        name = step.get("accessible_name")
        text += f".get_by_role({_py(step['role'])}{f', name={_py(name)}' if name else ''})"
    else:
        finder, field = next(((f, k) for f, k in _FINDERS.items() if step.get(k)), ("locator", "selector"))
        text += f".{finder}({_py(step.get(field))})"
    for other in step.get("alternative_selectors") or []:
        text += f".or_(page.locator({_py(other)}))"
    if step.get("target_description"):
        text += f".describe({_py(step['target_description'])})"
    return text


def _short(step: dict[str, Any]) -> str | None:
    """The usual Playwright line, which may leave something out. The caller checks that."""
    action = step["action"]
    timeout = f"timeout={step['timeout_ms']}" if step.get("timeout_ms") else ""

    def call(start: str, *args: str) -> str:
        return f"{start}({', '.join([*args, *([timeout] if timeout else [])])})"

    if action == "navigate":
        return call("page.goto", _address(str(step.get("url"))))
    if action == "check_responsive":
        return f"check_responsive({step.get('viewport_width')}, {step.get('viewport_height')})"
    for name, (known, field) in _PAGE_CHECKS.items():
        if known == action:
            value = str(step.get(field))
            return call(f"expect(page).{name}", _address(value) if field == "url" else _py(value))
    for name, known in _HELPERS.items():
        if known == action:
            return call(name, _find(step))
    if action == "assert_attribute":
        return call(f"expect({_find(step)}).to_have_attribute", _py(step.get("attribute")), _py(step.get("value")))
    for name, (known, field) in _CHECKS.items():
        if known == action:
            return call(f"expect({_find(step)}).{name}", *([_py(step.get(field))] if field else []))
    for name, (known, field) in _COMMANDS.items():
        if known == action:
            return call(f"{_find(step)}.{name}", *([_py(step.get(field))] if field else []))
    return None


def _line(step: dict[str, Any]) -> str:
    short = _short(step)
    if short is not None:
        try:
            if read_script(short) == [step]:
                return short
        except ScriptError:
            pass
    rest = {k: v for k, v in step.items() if k != "action" and v != []}
    return f"step({', '.join([_py(step['action']), *(f'{k}={_py(v)}' for k, v in rest.items())])})"


def plain_steps(steps: Any) -> list[dict[str, Any]] | None:
    """The steps in the form scripts are compared in, or None for a test with steps a script cannot hold."""
    known = set(FrontendActionStep.model_fields) | {"step_number"}
    if not isinstance(steps, list) or not steps:
        return None
    if not all(isinstance(s, dict) and {k for k, v in s.items() if v is not None} <= known for s in steps):
        return None
    try:
        return [FrontendActionStep.model_validate(s).model_dump(exclude_none=True) for s in steps]
    except ValidationError:
        return None


def write_script(title: str, steps: Any) -> str | None:
    """A script that reads back as exactly these steps, or None when that is not possible."""
    plain = plain_steps(steps)
    if plain is None:
        return None
    lines = [_line(s) for s in plain]
    code = "\n".join(lines)
    ours = [n for n in ("BASE_URL", "PASSWORD", "UNIQUE", "USERNAME", "check_responsive", "expect_kept_value", "restore_value", "step", "toggle") if re.search(rf"\b{n}\b", code)]
    clean = re.sub(r"^\[[^\]]*\]\s*", "", title)
    name = re.sub(r"[^a-z0-9]+", "_", clean.lower()).strip("_")[:60].strip("_") or "website"
    script = "\n".join(
        [
            "from playwright.sync_api import Page, expect",
            *([f"from webtester import {', '.join(ours)}"] if ours else []),
            "", "",
            f"def test_{name}(page: Page) -> None:",
            f"    {json.dumps(clean, ensure_ascii=False)}",
            *(f"    {line}" for line in lines),
            "",
        ]
    )
    try:
        return script if read_script(script) == plain else None
    except ScriptError:
        return None


def script_for(title: str, steps: Any, written: str | None) -> tuple[str | None, str]:
    """The script of a test and who wrote it. The AI's own text is kept as long as it says exactly these steps."""
    if written:
        try:
            if read_script(written) == plain_steps(steps):
                return written, "ai"
        except ScriptError:
            pass
    return write_script(title, steps), "ai_corrected" if written else "app"
