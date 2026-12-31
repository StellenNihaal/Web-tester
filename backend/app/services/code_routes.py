"""Finds the addresses that a website's code answers: API endpoints and pages.

Plain parsing, no AI. Supported: FastAPI, Flask, Django, Express-like servers, NestJS, Next.js, Laravel, plain PHP
files, React Router and Vue Router. What a framework decides only while running cannot be seen here.
"""
import ast
import posixpath
import re
from dataclasses import asdict, dataclass, field
from typing import Any

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD")
MAX_ROUTES = 400
_AUTH = re.compile(r"auth|login_?required|current_?user|permission|logged_?in|require_?(?:user|admin|role)|jwt|guard|sanctum|passport", re.I)
_AUTH_DEFINES = re.compile(r"no_?auth|allow_?any|optional|guest|unauth", re.I)
_SCRIPT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")


@dataclass
class Route:
    method: str
    path: str
    kind: str  # "api" or "page"
    framework: str
    file: str
    line: int
    handler: str = ""
    auth_required: bool = False
    code_file: str = ""  # where the handler's code is, when it is not at the route itself
    code_line: int = 0
    end_line: int = 0
    request_schema: dict[str, Any] | None = field(default=None)
    success_status: int | None = None  # only when the code states it

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _looks_like_auth(text: str) -> bool:
    return bool(_AUTH.search(text)) and not _AUTH_DEFINES.search(text)


def join_path(*parts: str) -> str:
    joined = "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    # ":id", "<int:id>", "[id]" and "{id?}" all become "{id}", as in an OpenAPI description.
    joined = re.sub(r"<(?:[\w.]+:)?(\w+)>", r"{\1}", joined)
    joined = re.sub(r"(?<=/):(\w+)(?:\([^/]*\))?\??", r"{\1}", joined)
    joined = re.sub(r"\{(\w+)(?::[^{}]*|\?)\}", r"{\1}", joined)
    return joined


def _line(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def _block_end(text: str, start: int) -> int:
    """Position of the bracket that closes the first one after `start`. A very long block is cut off."""
    end = min(len(text), start + 20_000)
    pairs = _brackets(text[start:end])
    return start + pairs[min(pairs)] if pairs else end


def _brackets(text: str) -> dict[int, int]:
    """Position of every "{" and of the "}" that closes it, or the end of the text; brackets inside texts are skipped."""
    pairs: dict[int, int] = {}
    opened: list[int] = []
    quote, i = "", 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c == "{":
            opened.append(i)
            pairs[i] = len(text)
        elif c == "}" and opened:
            pairs[opened.pop()] = i
        i += 1
    return pairs


# --- Python ----------------------------------------------------------------------------------


def _name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}".lstrip(".")
    return _name(node.func) if isinstance(node, ast.Call) else ""


def _text(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _module_file(files: dict[str, str], module: str, current: str, level: int = 0) -> str | None:
    """The file of an imported module. The project's root on the import path is unknown, so the end of the path decides."""
    tail = module.replace(".", "/")
    if level:
        base = current
        for _ in range(level):
            base = posixpath.dirname(base)
        candidates = [posixpath.join(base, tail).strip("/")]
        for c in candidates:
            for path in (f"{c}.py", f"{c}/__init__.py"):
                if path in files:
                    return path
        return None
    endings = (f"{tail}.py", f"{tail}/__init__.py")
    matches = [p for p in files if p.endswith(endings) and p.removesuffix(endings[0]).removesuffix(endings[1])[-1:] in ("", "/")]
    return min(matches, key=len) if matches else None


_TYPES = {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "EmailStr": "string", "list": "array", "dict": "object"}


def _annotation_type(node: ast.AST | None) -> tuple[str | None, bool]:
    """JSON type and whether None is allowed."""
    if node is None:
        return None, False
    if isinstance(node, ast.BinOp):
        sides = [node.left, node.right]
        optional = any(isinstance(s, ast.Constant) and s.value is None for s in sides)
        return next((t for t, _ in map(_annotation_type, sides) if t), None), optional
    if isinstance(node, ast.Subscript):
        outer = _name(node.value).rsplit(".", 1)[-1]
        if outer in ("Optional", "Annotated"):
            inner = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
            return _annotation_type(inner)[0], outer == "Optional"
        return _TYPES.get(outer.lower()), False
    return _TYPES.get(_name(node).rsplit(".", 1)[-1]), False


def _success_status(node: ast.AST | None) -> int | None:
    """201 from `status_code=201` or `status_code=status.HTTP_201_CREATED`."""
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    named = re.search(r"HTTP_(\d{3})_", _name(node) + "_")
    return int(named[1]) if named else None


def _python_routes(files: dict[str, str]) -> list[Route]:
    trees: dict[str, ast.Module] = {}
    for path, text in files.items():
        if path.endswith(".py"):
            try:
                trees[path] = ast.parse(text)
            except (SyntaxError, ValueError, RecursionError):
                continue

    imports: dict[str, dict[str, tuple[str | None, str]]] = {}  # file -> name -> (file, name there)
    routers: dict[tuple[str, str], tuple[str, str, bool]] = {}  # (file, variable) -> framework, prefix, needs login
    mounts: list[tuple[tuple[str, str], tuple[str, str], str | None, bool]] = []  # parent, child, prefix, needs login
    models: dict[str, dict[str, Any]] = {}

    for path, tree in trees.items():
        names = imports.setdefault(path, {})
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    module = ".".join(p for p in (node.module, alias.name) if p)
                    as_module = _module_file(files, module, path, node.level)
                    in_module = _module_file(files, node.module, path, node.level) if node.module else None
                    names[alias.asname or alias.name] = (as_module, "") if as_module else (in_module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    names[alias.asname or alias.name] = (_module_file(files, alias.name, path), "")
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                kind = _name(node.value.func).rsplit(".", 1)[-1]
                framework = {"FastAPI": "FastAPI", "APIRouter": "FastAPI", "Flask": "Flask", "Blueprint": "Flask"}.get(kind)
                if framework:
                    prefix = _text(_keyword(node.value, "prefix")) or _text(_keyword(node.value, "url_prefix"))
                    needs = _keyword(node.value, "dependencies")
                    for target in node.targets:
                        routers[(path, _name(target))] = (framework, prefix, needs is not None and _looks_like_auth(ast.unparse(needs)))
            elif isinstance(node, ast.ClassDef) and any(_name(b).endswith(("BaseModel", "Schema")) for b in node.bases):
                fields, required = {}, []
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        kind, optional = _annotation_type(item.annotation)
                        fields[item.target.id] = {"type": kind} if kind else {}
                        default = item.value
                        needed = default is None or (
                            isinstance(default, ast.Call) and default.args
                            and isinstance(default.args[0], ast.Constant) and default.args[0].value is Ellipsis
                        )
                        if needed and not optional:
                            required.append(item.target.id)
                if fields:
                    models[node.name] = {"type": "object", "properties": fields, "required": required}

    def target_of(path: str, node: ast.AST) -> tuple[str, str]:
        name = _name(node)
        head, _, rest = name.partition(".")
        found = imports.get(path, {}).get(head)
        if found and found[0]:
            return (found[0], found[1] or rest) if not (found[1] and rest) else (found[0], rest)
        return path, name

    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                if node.func.attr in ("include_router", "register_blueprint"):
                    prefix = _keyword(node, "prefix") or _keyword(node, "url_prefix")
                    needs = _keyword(node, "dependencies")
                    mounts.append((
                        target_of(path, node.func.value), target_of(path, node.args[0]),
                        _text(prefix) if prefix is not None else None, needs is not None and _looks_like_auth(ast.unparse(needs)),
                    ))

    def mounted(key: tuple[str, str], depth: int = 0) -> list[tuple[str, bool]]:
        """Every address prefix under which a router is reachable, and whether that way needs a login."""
        framework, own, needs = routers.get(key, ("", "", False))
        ways = []
        for parent, child, prefix, parent_needs in mounts:
            if child == key and depth < 6 and parent != key:
                here = (prefix if prefix is not None else own) if framework == "Flask" else join_path(prefix or "", own)
                ways += [(join_path(outer, here), a or parent_needs or needs) for outer, a in mounted(parent, depth + 1)]
        return ways or [(own, needs)]

    # Functions given to Depends() that check the login, also through another one: Depends(_project) -> get_current_user.
    needed_by: dict[tuple[str, str], tuple[bool, list[tuple[str, str]]]] = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [
                    c for part in [node.args.defaults, node.args.kw_defaults, [a.annotation for a in [*node.args.args, *node.args.kwonlyargs]]]
                    for p in part if p is not None for c in ast.walk(p)
                    if isinstance(c, ast.Call) and _name(c.func).endswith(("Depends", "Security"))
                ]
                if calls:
                    needed_by[(path, node.name)] = (
                        any(_looks_like_auth(ast.unparse(c)) for c in calls), [target_of(path, c.args[0]) for c in calls if c.args],
                    )

    def checks_login(key: tuple[str, str], depth: int = 0) -> bool:
        direct, others = needed_by.get(key, (False, []))
        return direct or depth < 5 and any(checks_login(other, depth + 1) for other in others)

    routes: list[Route] = []
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            others = " ".join(ast.unparse(d) for d in node.decorator_list if not isinstance(d, ast.Call) or not d.args)
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                key = target_of(path, decorator.func.value)
                verb = decorator.func.attr
                if key not in routers or (verb.upper() not in METHODS and verb not in ("route", "api_route")):
                    continue
                given = decorator.args[0] if decorator.args else _keyword(decorator, "path") or _keyword(decorator, "rule")
                if given is None or not isinstance(given, ast.Constant):
                    continue
                listed = _keyword(decorator, "methods")
                verbs = [verb.upper()] if verb.upper() in METHODS else [
                    _text(m).upper() for m in getattr(listed, "elts", []) if _text(m)
                ] or ["GET"]
                needs = _keyword(decorator, "dependencies")
                own_auth = checks_login((path, node.name)) or _looks_like_auth(others) or (needs is not None and _looks_like_auth(ast.unparse(needs)))
                for prefix, prefix_auth in mounted(key):
                    full = join_path(prefix, _text(given))
                    for method in verbs:
                        if method in METHODS:
                            routes.append(Route(
                                method, full, "api", routers[key][0], path, node.lineno, node.name, own_auth or prefix_auth,
                                end_line=node.end_lineno or node.lineno,
                                request_schema=_python_request(node, full, models) if routers[key][0] == "FastAPI" else None,
                                success_status=_success_status(_keyword(decorator, "status_code")),
                            ))
    return routes + _django_routes(files, trees)


def _python_request(function: ast.FunctionDef | ast.AsyncFunctionDef, path: str, models: dict[str, Any]) -> dict[str, Any] | None:
    schema: dict[str, Any] = {"parameters": []}
    arguments = function.args.args
    with_default = {a.arg for a in arguments[len(arguments) - len(function.args.defaults):]} if function.args.defaults else set()
    defaults = dict(zip([a.arg for a in arguments[len(arguments) - len(function.args.defaults):]], function.args.defaults))
    for argument in arguments:
        name = _name(argument.annotation) if argument.annotation is not None else ""
        if name.rsplit(".", 1)[-1] in models:
            schema["body"] = models[name.rsplit(".", 1)[-1]]
            continue
        kind, optional = _annotation_type(argument.annotation)
        in_path = f"{{{argument.arg}}}" in path
        default = defaults.get(argument.arg)
        if isinstance(default, ast.Call) and not _name(default.func).endswith("Query"):
            continue  # Depends, Header, File ...
        if kind or in_path:
            schema["parameters"].append({
                "name": argument.arg, "in": "path" if in_path else "query",
                "required": in_path or (argument.arg not in with_default and not optional), "schema": {"type": kind or "string"},
            })
    return schema if schema["parameters"] or "body" in schema else None


def _django_routes(files: dict[str, str], trees: dict[str, ast.Module]) -> list[Route]:
    found: list[tuple[str, int, str, str]] = []
    included: list[tuple[str, str, str]] = []  # child file, parent file, prefix
    for path, tree in trees.items():
        if not path.endswith("urls.py"):
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _name(node.func) == "path" and len(node.args) >= 2):
                continue
            view = node.args[1]
            if isinstance(view, ast.Call) and _name(view.func) == "include":
                child = _module_file(files, _text(view.args[0]), path) if view.args else None
                if child:
                    included.append((child, path, _text(node.args[0])))
            elif not _name(view).startswith("admin"):
                found.append((path, node.lineno, _text(node.args[0]), _name(view)))

    def prefix(path: str, depth: int = 0) -> str:
        for child, parent, given in included:
            if child == path and depth < 6:
                return join_path(prefix(parent, depth + 1), given)
        return ""

    routes = []
    for path, line, given, view in found:
        full = join_path(prefix(path), given) + ("/" if given.endswith("/") else "")
        routes.append(Route("GET", full, "api" if "/api/" in full else "page", "Django", path, line, view))
    return routes


# --- JavaScript ------------------------------------------------------------------------------

_JS_IMPORT = re.compile(
    r"""import\s+(?:\*\s+as\s+)?\{?\s*(\w+)[^;'"\n]{0,300}from\s+['"]([^'"]+)['"]|(?:const|let|var)\s+\{?\s*(\w+)\s*\}?\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)"""
)
_JS_ROUTER = re.compile(r"(?:const|let|var)\s+(\w+)(?:\s*:\s*\w+)?\s*=\s*(?:await\s+)?(?:new\s+)?(?:express|(?:(?:express|require\(\s*['\"]express['\"]\s*\))\.)?Router|fastify|Fastify|Koa|Hono)\b\s*(?:<[^>]*>)?\(")
_JS_ROUTE = re.compile(r"""\b(\w+)\s*\.\s*(get|post|put|patch|delete)\s*\(\s*(['"`])(/[^'"`\n]*|\*?)\3\s*,""")
_JS_CHAIN = re.compile(r"""\b(\w+)\s*\.\s*route\s*\(\s*(['"`])(/[^'"`\n]*)\2\s*\)""")
_JS_MOUNT = re.compile(r"""\b(\w+)\s*\.\s*(?:use|route|register)\s*\(\s*(['"`])(/[^'"`\n]*)\2\s*,([^;\n]*)""")


def _js_file(files: dict[str, str], module: str, current: str) -> str | None:
    if not module.startswith("."):
        return None
    base = posixpath.normpath(posixpath.join(posixpath.dirname(current), module))
    stem = re.sub(r"\.(?:js|mjs|cjs)$", "", base)
    for candidate in (base, *(f"{stem}{e}" for e in _SCRIPT), *(f"{stem}/index{e}" for e in _SCRIPT)):
        if candidate in files:
            return candidate
    return None


def _script_routes(files: dict[str, str]) -> list[Route]:
    routes: list[Route] = []
    scripts = {p: t for p, t in files.items() if p.endswith(_SCRIPT)}
    imports: dict[str, dict[str, str]] = {}
    routers: dict[str, set[str]] = {}
    for path, text in scripts.items():
        for m in _JS_IMPORT.finditer(text):
            target = _js_file(files, m[2] or m[4], path)
            if target:
                imports.setdefault(path, {})[m[1] or m[3]] = target
        names = set(_JS_ROUTER.findall(text))
        if names:
            routers[path] = names

    mounts: dict[str, list[tuple[str, str, bool]]] = {}  # mounted file -> (file it is mounted in, prefix, needs login)
    for path in routers:
        for m in _JS_MOUNT.finditer(scripts[path]):
            if m[1] in routers[path]:
                for name in re.findall(r"\w+", m[4]):
                    target = imports.get(path, {}).get(name)
                    if target and target in routers:
                        mounts.setdefault(target, []).append((path, m[3], _looks_like_auth(m[4])))

    def prefixes(path: str, depth: int = 0) -> list[tuple[str, bool]]:
        ways = []
        for parent, prefix, needs in mounts.get(path, []):
            if depth < 6 and parent != path:
                ways += [(join_path(outer, prefix), a or needs) for outer, a in prefixes(parent, depth + 1)]
        return ways or [("", False)]

    def first_guard(path: str) -> int:
        """Where a file starts to check the login of everything below: router.use(requireAuth)."""
        for m in re.finditer(r"\b(\w+)\s*\.\s*use\s*\(([^;\n]{0,300})", scripts[path]):
            if m[1] in routers[path] and not m[2].lstrip().startswith(("'", '"', "`")) and _looks_like_auth(m[2]):
                return m.start()
        return len(scripts[path])

    guards = {path: first_guard(path) for path in routers}

    def add(path: str, text: str, position: int, method: str, given: str, rest: str) -> None:
        if len(routes) > 10 * MAX_ROUTES:
            return
        guarded = position > guards[path]
        for prefix, needs in prefixes(path):
            line = _line(text, position)
            routes.append(Route(
                method.upper(), join_path(prefix, given), "api", "Node.js", path, line,
                auth_required=needs or guarded or _looks_like_auth(rest), end_line=line + 30,
            ))

    for path in routers:
        text = scripts[path]
        for m in _JS_ROUTE.finditer(text):
            if m[1] in routers[path] and m[4].startswith("/"):
                # Only what stands between the address and the handler's body: `auth, (req, res) => {`
                rest = re.split(r"=>|\bfunction\b|\n", text[m.end(): m.end() + 300], maxsplit=1)[0]
                add(path, text, m.start(), m[2], m[4], rest)
        for m in _JS_CHAIN.finditer(text):
            if m[1] in routers[path]:
                chain = text[m.end(): m.end() + 3000].split(";", 1)[0]
                for verb in re.finditer(r"^\s{0,200}\.\s*(get|post|put|patch|delete)\s*\(([^)]{0,300})|\)\s{0,200}\.\s*(get|post|put|patch|delete)\s*\(([^)]{0,300})", chain):
                    add(path, text, m.end() + verb.start(), verb[1] or verb[3], m[3], verb[2] or verb[4])

    for path, text in scripts.items():
        controller = re.search(r"@Controller\(\s*(?:['\"`]([^'\"`]*)['\"`])?\s*\)", text)
        if controller:
            guarded = "@UseGuards" in text[: controller.end() + 300].split("class ")[0]
            for m in re.finditer(r"@(Get|Post|Put|Patch|Delete)\(\s*(?:['\"`]([^'\"`]*)['\"`])?\s*\)([^{]*)", text):
                line = _line(text, m.start())
                routes.append(Route(
                    m[1].upper(), join_path(controller[1] or "", m[2] or ""), "api", "NestJS", path, line,
                    auth_required=guarded or "@UseGuards" in m[3], end_line=line + 30,
                ))
        routes += _next_routes(path, text)
        for m in re.finditer(r"""<Route\b[^>]{0,400}?\bpath=\{?['"]([^'"]+)['"]|\bpath\s*:\s*['"](/[^'"]*)['"]\s*,\s*(?:name|component|element|children|lazy|meta)\b""", text):
            given = m[1] or m[2]
            if "*" not in given:
                line = _line(text, m.start())
                routes.append(Route("GET", join_path(given), "page", "Browser router", path, line, end_line=line + 5))
    return routes


def _next_routes(path: str, text: str) -> list[Route]:
    routes = []
    if m := re.search(r"(?:^|/)app/(.*?)/?(route|page)\.(?:js|jsx|ts|tsx)$", path):
        parts = [p for p in m[1].split("/") if p and not (p.startswith("(") and p.endswith(")"))]
        full = join_path(*(re.sub(r"^\[+(?:\.\.\.)?(\w+)\]+$", r"{\1}", p) for p in parts))
        if m[2] == "page":
            routes.append(Route("GET", full, "page", "Next.js", path, 1, end_line=40))
        for verb in re.finditer(r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE)\b", text) if m[2] == "route" else ():
            line = _line(text, verb.start())
            body = text[verb.start(): _block_end(text, verb.start())]
            routes.append(Route(verb[1], full, "api", "Next.js", path, line, verb[1], bool(re.search(r"getServerSession|\bauth\(|getToken|currentUser", body)), end_line=line + body.count("\n")))
    elif m := re.search(r"(?:^|/)pages/(api/.*?)\.(?:js|ts)$", path):
        full = join_path(*(re.sub(r"^\[+(?:\.\.\.)?(\w+)\]+$", r"{\1}", p) for p in m[1].split("/") if p != "index"))
        verbs = sorted(set(re.findall(r"method\s*[!=]==?\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]", text))) or ["GET"]
        routes += [Route(v, full, "api", "Next.js", path, 1, auth_required=bool(re.search(r"getServerSession|getToken", text)), end_line=60) for v in verbs]
    return routes


# --- PHP -------------------------------------------------------------------------------------

_LARAVEL_GROUP = re.compile(r"Route::((?:(?!Route::)[^;{]){0,400}?)\bgroup\s*\(((?:(?!function)[^;{]){0,400})(?:static\s+)?function\s*\([^)]{0,200}\)[^{;]{0,200}\{")
_LARAVEL_ROUTE = re.compile(r"Route::((?:(?!Route::)[^;{]){0,400}?)\b(get|post|put|patch|delete|apiResource|resource)\s*\(\s*['\"]([^'\"]*)['\"]\s*,?([^;{]{0,400})")
_RESOURCE = [("GET", "", "index"), ("POST", "", "store"), ("GET", "/{id}", "show"), ("PUT", "/{id}", "update"), ("DELETE", "/{id}", "destroy")]


def _laravel_prefix(chain: str) -> str:
    m = re.search(r"prefix['\"]?\s*(?:\(|=>)\s*['\"]([^'\"]*)", chain)
    return m[1] if m else ""


def _laravel_auth(chain: str) -> bool:
    return bool(re.search(r"middleware['\"]?\s*(?:\(|=>)[^)]*?['\"](?:auth|jwt|can:|role:|permission:)", chain))


def _php_routes(files: dict[str, str]) -> list[Route]:
    routes: list[Route] = []
    laravel = [p for p in files if re.search(r"(?:^|/)routes/(?:api|web)\.php$", p)]
    for path in laravel:
        text, api = files[path], path.endswith("api.php")
        blocks = _brackets(text)
        groups = [
            (m.end() - 1, blocks.get(m.end() - 1, len(text)), _laravel_prefix(m[1] + m[2]), _laravel_auth(m[1] + m[2]), m[1] + m[2])
            for m in _LARAVEL_GROUP.finditer(text)
        ][:300]
        for m in _LARAVEL_ROUTE.finditer(text):
            if len(routes) > 10 * MAX_ROUTES:
                break
            if text.rfind("\n", 0, m.start()) < text.rfind("//", 0, m.start()):
                continue  # commented out
            around = [g for g in groups if g[0] < m.start() < g[1]]
            prefix = join_path("api" if api else "", *(g[2] for g in around), _laravel_prefix(m[1]))
            auth = any(g[3] for g in around) or _laravel_auth(m[1] + m[4])
            line = _line(text, m.start())
            handler = re.search(r"(\w+)::class\s*(?:,\s*['\"](\w+)['\"])?|['\"](\w+)@(\w+)['\"]", m[4])
            name, action = ((handler[1] or handler[3]), (handler[2] or handler[4] or "")) if handler else ("", "")
            grouped = re.search(r"(\w+)::class", " ".join(g[4] for g in around if "controller" in g[4]))
            if not name and grouped and (short := re.match(r"\s*['\"](\w+)['\"]", m[4])):
                name, action = grouped[1], short[1]
            verbs = _RESOURCE if m[2] in ("resource", "apiResource") else [(m[2].upper(), "", action or "__invoke")]
            for verb, extra, method_name in verbs:
                code_file, code_line, end = _php_method(files, name, method_name)
                routes.append(Route(
                    verb, join_path(prefix, m[3]) + extra, "api" if api else "page", "Laravel", path, line,
                    f"{name}@{method_name}" if name else "", auth, code_file, code_line, end or line + 15,
                ))
    if laravel:
        return routes
    for path, text in files.items():
        if not path.endswith(".php") or re.search(r"(?:^|/)(?:inc|includes?|config|classes|lib|tests?)/", path):
            continue
        reads = re.search(r"\$_(?:GET|POST|REQUEST)|php://input|REQUEST_METHOD", text)
        api = "application/json" in text or ("json_encode" in text and reads and "<html" not in text.lower())
        if not api and not re.search(r"<html|<form|<body", text, re.I):
            continue
        writes = re.search(r"\$_POST|php://input|REQUEST_METHOD['\"]\]\s*={2,3}\s*['\"]POST", text)
        auth = bool(re.search(r"(?:isset|empty)\s*\(\s*\$_SESSION\[", text))
        # A page is opened with GET, also when its form is sent back to it.
        routes.append(Route("POST" if writes and api else "GET", join_path(path), "api" if api else "page", "PHP", path, 1, "", auth, end_line=80))
    return routes


def _php_method(files: dict[str, str], name: str, method: str) -> tuple[str, int, int]:
    if name and method:
        for path, text in files.items():
            if path.endswith(f"/{name}.php") or path == f"{name}.php":
                m = re.search(rf"function\s+{re.escape(method)}\s*\(", text)
                if m:
                    return path, _line(text, m.start()), _line(text, _block_end(text, m.end()))
    return "", 0, 0


# --- All -------------------------------------------------------------------------------------


def is_test_file(path: str, text: str = "") -> bool:
    if re.search(r"(?:^|/)(?:tests?|__tests__|spec|e2e|cypress|fixtures)/|(?:^|/)conftest|[.-](?:test|spec)\.\w+$|_test\.py$", path, re.I):
        return True
    # "test_cases.py" can be a normal part of a website about tests.
    return bool(re.search(r"(?:^|/)test_\w+\.py$", path)) and bool(re.search(r"^\s*(?:async\s+)?def test_", text, re.M))


def find_routes(files: dict[str, str]) -> list[Route]:
    """Every address found, in a stable order. The same address can be in it twice when two handlers claim it."""
    own = {p: t for p, t in files.items() if not is_test_file(p, t)}
    routes = _python_routes(own) + _script_routes(own) + _php_routes(own)
    routes.sort(key=lambda r: (r.kind, r.path, METHODS.index(r.method), r.file, r.line))
    return routes


def path_matches(template: str, path: str) -> bool:
    """Whether "/users/{id}" is the route of "/users/7"."""
    pattern = "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in re.split(r"(\{\w+\})", template.rstrip("/")))
    return re.fullmatch(pattern, path.split("?")[0].rstrip("/")) is not None
