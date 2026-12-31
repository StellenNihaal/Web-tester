"""Looks for likely bugs in source code by fixed rules, without AI.

A rule reports what is written in the code, so the same code always gives the same result. A finding is a place worth
looking at, not a proven bug: the rules cannot see what a framework or a caller already takes care of.
"""
import ast
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.services.code_routes import Route, is_test_file
from app.services.code_source import SourceCode

SEVERITIES = ("critical", "high", "medium", "low")
MAX_PER_RULE = 25


@dataclass(frozen=True)
class Rule:
    severity: str
    area: str
    title: str
    why: str
    fix: str


RULES: dict[str, Rule] = {
    "sql_injection": Rule("critical", "Security", "Values are put straight into an SQL query",
        "Somebody can type SQL into a field and read, change or delete the whole database.",
        "Use placeholders and pass the values separately, for example execute(\"... WHERE id = %s\", (id,)) or a prepared statement."),
    "file_inclusion": Rule("critical", "Security", "The visitor decides which file is loaded",
        "A changed address can load files that nobody should see, or run other code.",
        "Compare the value with a fixed list of allowed names before the file is loaded."),
    "code_from_text": Rule("high", "Security", "Text is run as program code",
        "If any part of the text comes from a user, that user can run anything on the server or in the browser.",
        "Replace eval/exec with a normal function, a lookup table or a JSON parser."),
    "shell_command": Rule("high", "Security", "A system command is built from variables",
        "A value with special characters can start other commands on the server.",
        "Pass the command as a list without a shell, or escape every value (escapeshellarg in PHP)."),
    "unsafe_loading": Rule("high", "Security", "Stored data is loaded in an unsafe way",
        "Data that was tampered with can run code while it is being loaded.",
        "Use yaml.safe_load, or JSON instead of unserialize."),
    "raw_output": Rule("high", "Security", "Visitor input is shown on the page without escaping",
        "Somebody can place a script in the page that steals the login of other users.",
        "Escape it before output: htmlspecialchars($value, ENT_QUOTES)."),
    "raw_html": Rule("medium", "Security", "HTML is inserted without escaping",
        "When the content comes from a user or another system, it can contain a script.",
        "Insert it as text (textContent, {value}, {{ $value }}), or clean the HTML first, for example with DOMPurify."),
    "weak_password_hash": Rule("high", "Security", "Passwords are hashed with a fast, outdated method",
        "Leaked MD5 or SHA-1 hashes are turned back into passwords within minutes.",
        "Use password_hash() and password_verify(), or bcrypt/argon2."),
    "certificate_check_off": Rule("high", "Security", "The certificate check of a connection is switched off",
        "Somebody in between can read and change what is sent, without anybody noticing.",
        "Remove the option. For an own certificate, name its CA file instead."),
    "secret_in_code": Rule("high", "Security", "A password or key is written in the code",
        "Everybody who can see the code can use it, and it stays in the history of the repository.",
        "Move it to an environment variable and replace the old one, because it must count as known."),
    "no_login_check": Rule("medium", "Security", "An address that changes data has no visible login check",
        "Other addresses of this website check the login. If this one does not, anybody can call it.",
        "Add the same login check as on the other addresses. Ignore this if it is meant to be public or is protected elsewhere."),
    "debug_on": Rule("medium", "Configuration", "Debug mode is switched on in the code",
        "On the live website an error page would show code, settings and paths to visitors.",
        "Read it from an environment variable that is off on the live website."),
    "cannot_be_read": Rule("high", "Bugs", "The file has a syntax error",
        "Python cannot load this file, so everything that uses it fails.",
        "Correct the line. If the file is written for Python 2, convert it."),
    "duplicate_route": Rule("medium", "Bugs", "The same address is defined twice",
        "Only one of them is ever used, so a change in the other one has no effect.",
        "Remove one, or give it another address or method."),
    "hidden_error": Rule("medium", "Bugs", "An error is caught and ignored",
        "When something fails here nobody finds out: the user sees no message and the log stays empty.",
        "Log the error and tell the user, or catch only the one error that is expected."),
    "shared_default": Rule("medium", "Bugs", "A default value is shared between calls",
        "A list or dictionary as default is created once. What one call adds is still there in the next call.",
        "Use None as default and create the list inside the function."),
    "left_over_debug": Rule("medium", "Bugs", "A debugging stop was left in the code",
        "It stops the page and shows internal data to the visitor, or halts the browser.",
        "Remove the line."),
    "mass_assignment": Rule("medium", "Security", "Every column can be filled from a request",
        "A visitor can add fields to a form, such as is_admin, and they are saved.",
        "List the allowed columns in $fillable."),
    "no_timeout": Rule("low", "Reliability", "A request to another server has no time limit",
        "If the other server does not answer, this page hangs as well.",
        "Add a limit, for example timeout=10."),
}


def _finding(rule: str, path: str, line: int, text: str, note: str = "") -> dict[str, Any]:
    r = RULES[rule]
    lines = text.split("\n")
    code = lines[line - 1].strip()[:240] if 0 < line <= len(lines) else ""
    return {
        "rule": rule, "source": "rule", "severity": r.severity, "area": r.area, "title": r.title, "why": r.why,
        "fix": r.fix, "file": path, "line": line, "code": code, "fixed_code": "", "note": note,
    }


# --- Python ----------------------------------------------------------------------------------

_SQL = r"\b(?:SELECT\s.{1,300}?\sFROM|INSERT\s{1,9}INTO|UPDATE\s{1,9}\S{1,80}\s{1,9}SET|DELETE\s{1,9}FROM)\b"
_SQL_RE = re.compile(_SQL, re.I | re.S)


def _built_text(node: ast.AST) -> str | None:
    """The fixed parts of a text that is put together with values; None for any other expression."""
    if isinstance(node, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in node.values):
        return "".join(str(v.value) if isinstance(v, ast.Constant) else "x" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        texts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        return " ".join(texts) if texts and any(isinstance(n, (ast.Name, ast.Attribute, ast.Call)) for n in ast.walk(node)) else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return node.func.value.value if isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str) else None
    return None


def _python(path: str, text: str) -> list[tuple[str, int, str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [("cannot_be_read", exc.lineno or 1, str(exc.msg or ""))]
    except (ValueError, RecursionError):
        return []
    found: list[tuple[str, int, str]] = []
    lines = text.split("\n")

    def _explained(node: ast.ExceptHandler) -> bool:
        """A comment says why the error does not matter, so it was a decision."""
        return any("#" in line for line in lines[node.lineno - 1: node.end_lineno])

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            broad = node.type is None or ast.unparse(node.type) in ("Exception", "BaseException")
            if broad and all(isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in node.body) and not _explained(node):
                found.append(("hidden_error", node.lineno, ""))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    found.append(("shared_default", default.lineno, f"in {node.name}()"))
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            last = name.rsplit(".", 1)[-1]
            options = {k.arg: k.value for k in node.keywords}
            fixed = not node.args or isinstance(node.args[0], ast.Constant)
            if name in ("eval", "exec") and not fixed:
                found.append(("code_from_text", node.lineno, ""))
            elif last in ("execute", "executemany", "raw") and node.args:
                query = node.args[0]
                if isinstance(query, ast.Call) and ast.unparse(query.func).rsplit(".", 1)[-1] == "text" and query.args:
                    query = query.args[0]
                if _SQL_RE.search(_built_text(query) or ""):
                    found.append(("sql_injection", node.lineno, ""))
            elif name == "os.system" and not fixed:
                found.append(("shell_command", node.lineno, ""))
            elif name.startswith("subprocess.") and getattr(options.get("shell"), "value", None) is True and not fixed:
                found.append(("shell_command", node.lineno, ""))
            elif name == "yaml.load" and "Safe" not in ast.unparse(node):
                found.append(("unsafe_loading", node.lineno, ""))
            elif re.fullmatch(r"requests\.(?:get|post|put|patch|delete|head|request)", name) and "timeout" not in options and None not in options:
                found.append(("no_timeout", node.lineno, ""))
            elif last == "run" and getattr(options.get("debug"), "value", None) is True:
                found.append(("debug_on", node.lineno, ""))
            if getattr(options.get("verify"), "value", None) is False and re.match(r"(?:requests|httpx)\.", name):
                found.append(("certificate_check_off", node.lineno, ""))
    if path.endswith("settings.py") and (m := re.search(r"^DEBUG\s*=\s*True\b", text, re.M)):
        found.append(("debug_on", text.count("\n", 0, m.start()) + 1, ""))
    return found


# --- JavaScript and PHP: patterns ------------------------------------------------------------

_INPUT = r"\$_(?:GET|POST|REQUEST|COOKIE)\b"
_JS_RULES = [
    ("code_from_text", re.compile(r"(?<![\w.$])eval\s*\(\s*(?!['\"`][^'\"`]{0,400}['\"`]\s*\))|\bnew\s+Function\s*\(")),
    ("sql_injection", re.compile(r"\b(?:query|execute|raw)\s*\(\s*(?:`[^`]{0,400}?" + _SQL + r"[^`]{0,400}\$\{|['\"][^'\"\n]{0,400}?" + _SQL + r"[^'\"\n]{0,400}['\"]\s*\+)", re.I)),
    ("shell_command", re.compile(r"\bexec(?:Sync)?\s*\(\s*(?:`[^`]{0,400}\$\{|['\"][^'\"\n]{0,400}['\"]\s*\+)")),
    ("raw_html", re.compile(r"\.(?:innerHTML|outerHTML)\s*\+?=\s*(?!\s*(?:['\"][^'\"\n]{0,400}['\"]|`[^`$]{0,400}`)\s*;?\s*$)(?!=)|dangerouslySetInnerHTML|\bv-html=|\{@html\s", re.M)),
    ("hidden_error", re.compile(r"\bcatch\s*(?:\([^)]{0,400}\))?\s*\{\s*\}|\.catch\(\s*\(\s*\w*\s*\)\s*=>\s*\{\s*\}\s*\)")),
    ("certificate_check_off", re.compile(r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED['\"]?\]?\s*=\s*['\"]?0")),
    ("left_over_debug", re.compile(r"^[ \t]*debugger\s*;?\s*$", re.M)),
]
_PHP_RULES = [
    ("sql_injection", re.compile(r"(?:query|prepare|exec|raw|select|statement)\s*\(\s*(?:\$\w+\s*,\s*)?\"[^\"]{0,400}?" + _SQL + r"[^\"]{0,400}?(?:\{?\$\w|\"\s*\.\s*\$)", re.I)),
    ("sql_injection", re.compile(r"(?:=|\()\s*\"[^\"]{0,400}?" + _SQL + r"[^\"]{0,400}?(?:\{?\$\w|\"\s*\.\s*\$)", re.I)),
    ("sql_injection", re.compile(r"(?:=|\()\s*'[^']{0,400}?" + _SQL + r"[^']{0,400}'\s*\.\s*\$", re.I)),
    ("file_inclusion", re.compile(r"\b(?:include|require)(?:_once)?\b[^;\n]{0,400}" + _INPUT)),
    ("raw_output", re.compile(r"(?:\becho\b|<\?=)(?![^;\n]{0,400}(?:htmlspecialchars|htmlentities|intval|\(int\)|strip_tags|json_encode|urlencode))[^;\n]{0,400}" + _INPUT + r"\[")),
    ("weak_password_hash", re.compile(r"\b(?:md5|sha1)\s*\(\s*[^)\n]{0,400}(?:password|passwd|pwd|\bpass\b)", re.I)),
    ("code_from_text", re.compile(r"(?<![\w>$:])eval\s*\(\s*\$")),
    ("shell_command", re.compile(r"(?<![\w>$:])(?:exec|shell_exec|system|passthru|popen)\s*\((?![^;\n]{0,400}escapeshell)[^;\n]{0,400}\$")),
    ("unsafe_loading", re.compile(r"\bunserialize\s*\(\s*" + _INPUT)),
    ("raw_html", re.compile(r"\{!!\s*\$")),
    ("hidden_error", re.compile(r"\bcatch\s*\([^)]{0,400}\)\s*\{\s*\}")),
    ("mass_assignment", re.compile(r"\$guarded\s*=\s*\[\s*\]")),
    ("left_over_debug", re.compile(r"^[ \t]*(?:dd|var_dump|dump)\s*\(", re.M)),
    ("certificate_check_off", re.compile(r"CURLOPT_SSL_VERIFYPEER\s*(?:,|=>)\s*(?:false|0)", re.I)),
]
_COMMENT = re.compile(r"\s*(?://|#|\*|/\*|<!--|\{\{--)")


def _patterns(text: str, rules: list[tuple[str, re.Pattern[str]]]) -> list[tuple[str, int, str]]:
    lines = text.split("\n")
    found = []
    for first, window in _windows(lines):
        for rule, pattern in rules:
            for m in pattern.finditer(window):
                start = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
                line = first + window.count("\n", 0, start)
                if not _COMMENT.match(lines[line - 1]):
                    found.append((rule, line, ""))
    return found


def _windows(lines: list[str], size: int = 3000, overlap: int = 12) -> list[tuple[int, str]]:
    """Overlapping parts of a file with the number of their first line.

    The code comes from strangers: a pattern on a whole file could be made to run for hours. A part limits that.
    """
    parts, start = [], 0
    while start < len(lines):
        end, length = start, 0
        while end < len(lines) and (end == start or length + len(lines[end]) < size):
            length += len(lines[end]) + 1
            end += 1
        parts.append((start + 1, "\n".join(lines[start:end])[: 2 * size]))
        if end >= len(lines):
            break
        start = max(start + 1, end - min(overlap, (end - start) // 2))
    return parts


# --- Routes ----------------------------------------------------------------------------------

_PUBLIC = re.compile(r"login|log-in|signin|sign-in|register|signup|sign-up|logout|password|forgot|reset|verify|webhook|callback|contact|subscribe|newsletter|token|health|search", re.I)


def _route_findings(routes: list[Route]) -> list[tuple[str, str, int, str]]:
    api = [r for r in routes if r.kind == "api"]
    found = []
    if any(r.auth_required for r in api):
        for r in api:
            if r.method in ("POST", "PUT", "PATCH", "DELETE") and not r.auth_required and not _PUBLIC.search(r.path):
                found.append(("no_login_check", r.file, r.line, f"{r.method} {r.path}"))
    seen: dict[tuple[str, str], Route] = {}
    for r in routes:
        first = seen.setdefault((r.method, r.path), r)
        # Two programs in one repository can both answer "/": only the same framework in the same program clashes.
        if first is not r and r.framework in ("FastAPI", "Flask", "Node.js", "Laravel") and (
            r.framework == first.framework and r.file == first.file and r.line != first.line
        ):
            found.append(("duplicate_route", r.file, r.line, f"{r.method} {r.path} is also in line {first.line}"))
    return found


def check_code(code: SourceCode, routes: list[Route]) -> tuple[list[dict[str, Any]], int]:
    """The findings, most serious first, and how many more there are of rules with very many places."""
    places: list[tuple[str, str, int, str]] = []
    for path, text in code.files.items():
        if is_test_file(path, text):
            continue
        if path.endswith(".py"):
            found = _python(path, text)
        elif path.endswith((".php", ".twig")):
            found = _patterns(text, _PHP_RULES)
        elif path.endswith(".html"):
            found = []
        else:
            found = _patterns(text, _JS_RULES) if "." in path and not path.endswith((".json", ".txt", ".toml")) else []
        places += [(rule, path, line, note) for rule, line, note in found]
    places += [("secret_in_code", path, line, kind) for path, line, kind in code.secrets if not is_test_file(path, code.files[path])]
    places += _route_findings(routes)

    findings, count, left_out, seen = [], Counter(), 0, set()
    for rule, path, line, note in places:
        if (rule, path, line) in seen:
            continue
        seen.add((rule, path, line))
        count[rule] += 1
        if count[rule] > MAX_PER_RULE:
            left_out += 1
            continue
        findings.append(_finding(rule, path, line, code.files.get(path, ""), note))
    return sort_findings(findings), left_out


def sort_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(findings, key=lambda f: (SEVERITIES.index(f["severity"]), f["rule"], f["file"], f["line"]))
