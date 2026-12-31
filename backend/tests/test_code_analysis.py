"""Reading source code: which files, which addresses, which bugs, and that no secret gets out (no database needed)."""
import io
import json
import time
import zipfile

import pytest

from app.config import settings
from app.services import code_source
from app.services.code_analyzer import CodeAnalysisService, handler_code, quoted_line
from app.services.code_routes import find_routes, join_path, path_matches
from app.services.code_rules import check_code
from app.services.code_source import CodeSourceError, SourceCode, mask_secrets, read_folder, read_zip


def make_zip(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def source(files: dict[str, str]) -> SourceCode:
    code = SourceCode()
    for path, text in files.items():
        code.add(path, text.encode())
    return code


def routes_of(files: dict[str, str]) -> dict[str, bool]:
    return {f"{r.method} {r.path}": r.auth_required for r in find_routes(files)}


def rules_of(path: str, text: str) -> list[str]:
    return [f["rule"] for f in check_code(source({path: text}), [])[0]]


# --- Reading ---------------------------------------------------------------------------------


def test_zip_keeps_code_and_leaves_out_everything_else() -> None:
    code = read_zip(make_zip({
        "shop-main/app/main.py": "x = 1\r\ny = 2\r\n", "shop-main/.env": "DB_PASSWORD=hunter2222", "shop-main/logo.png": b"\x89PNG",
        "shop-main/node_modules/a/index.js": "a", "shop-main/vendor/b.php": "<?php", "shop-main/a.min.js": "a",
        "shop-main/../../evil.py": "x", "shop-main/.git/hook.py": "x", "shop-main/big.js": "x\n" * 300_000,
    }))
    assert code.files == {"app/main.py": "x = 1\ny = 2\n"}
    assert code.skipped == 1


def test_zip_that_is_no_zip_or_has_no_code_is_refused() -> None:
    with pytest.raises(CodeSourceError, match="not a readable ZIP"):
        read_zip(b"PK\x03\x04 nonsense")
    with pytest.raises(CodeSourceError, match="No source code"):
        read_zip(make_zip({"readme.md": "hello"}))


def test_zip_that_unpacks_to_very_much_stops_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(code_source, "MAX_TOTAL_BYTES", 1000)
    code = read_zip(make_zip({f"f{i}.py": "a = 1\n" * 100 for i in range(20)}))
    assert code.total_bytes <= 1000 and code.skipped == 19


def test_folder_must_be_inside_an_allowed_one(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "shop" / "node_modules").mkdir(parents=True)
    (tmp_path / "shop" / "a.py").write_text("x = 1")
    (tmp_path / "shop" / "node_modules" / "b.js").write_text("x")
    (tmp_path / "other").mkdir()
    monkeypatch.setattr(settings, "CODE_FOLDERS", [])
    with pytest.raises(CodeSourceError, match="switched off"):
        read_folder(str(tmp_path / "shop"))
    monkeypatch.setattr(settings, "CODE_FOLDERS", [str(tmp_path / "shop")])
    assert list(read_folder(str(tmp_path / "shop")).files) == ["a.py"]
    for outside in (tmp_path / "other", tmp_path / "shop" / ".." / "other", tmp_path):
        with pytest.raises(CodeSourceError, match="not inside"):
            read_folder(str(outside))


def test_secrets_are_masked_on_the_same_lines_and_only_real_ones_reported() -> None:
    text = "\n".join([
        "$db = 'mysql://root:Tr0ub4dor@localhost/shop';",
        "'password' => 'required|min:8',",
        'API_KEY = "a8f5f167f44f4964e6c998dee827110c"',
        'password = "your-password-here"',
        "-----BEGIN PRIVATE KEY-----", "MIIEvQIBADANBg", "-----END PRIVATE KEY-----",
        "token = create_token(user)",
    ])
    masked, found = mask_secrets(text)
    assert masked.count("\n") == text.count("\n")
    for secret in ("Tr0ub4dor", "a8f5f167", "MIIEvQ"):
        assert secret not in masked
    assert "required|min:8" in masked and "create_token(user)" in masked
    assert [line for line, _ in found] == [1, 3, 5]


# --- Routes ----------------------------------------------------------------------------------


def test_paths_are_written_like_in_an_api_description() -> None:
    assert join_path("api/", "/users/:id") == "/api/users/{id}"
    assert join_path("<int:pk>/", "") == "/{pk}"
    assert join_path("/u/{id?}") == "/u/{id}"
    assert path_matches("/users/{id}", "/users/7?x=1") and not path_matches("/users/{id}", "/users/7/orders")


def test_fastapi_prefixes_logins_and_bodies() -> None:
    files = {
        "app/main.py": "from fastapi import FastAPI\nfrom app.api.orders import router as orders_router\nfrom app.api import users\n"
        "app = FastAPI()\napp.include_router(orders_router, prefix='/api')\napp.include_router(users.router)\n"
        "@app.get('/health')\ndef health(): return {}\n",
        "app/api/orders.py": "from fastapi import APIRouter, Depends\nfrom pydantic import BaseModel\n"
        "router = APIRouter(prefix='/orders')\nclass Order(BaseModel):\n    sku: str\n    amount: int = 1\n    note: str | None = None\n"
        "@router.post('')\ndef create(order: Order, user=Depends(get_current_user)): ...\n"
        "@router.get('/{order_id}')\ndef read(order_id: int, full: bool = False): ...\n",
        "app/api/users.py": "from fastapi import APIRouter, Depends\nrouter = APIRouter(prefix='/users', dependencies=[Depends(require_admin)])\n"
        "@router.delete('/{id}')\ndef remove(id: int): ...\n",
        "app/api/__init__.py": "",
        "tests/test_x.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/only-in-a-test')\ndef x(): ...\n",
    }
    assert routes_of(files) == {
        "GET /health": False, "POST /api/orders": True, "GET /api/orders/{order_id}": False, "DELETE /users/{id}": True,
    }
    create, read = (next(r for r in find_routes(files) if r.handler == name) for name in ("create", "read"))
    assert create.request_schema["body"]["required"] == ["sku"]
    assert create.request_schema["body"]["properties"]["amount"] == {"type": "integer"}
    assert [(p["name"], p["in"], p["required"]) for p in read.request_schema["parameters"]] == [("order_id", "path", True), ("full", "query", False)]


def test_fastapi_login_check_behind_another_dependency_and_a_file_named_like_a_test() -> None:
    assert routes_of({
        "app/main.py": "from fastapi import FastAPI\nfrom app.api.test_cases import router\napp = FastAPI()\napp.include_router(router)\n",
        "app/api/test_cases.py": "from fastapi import APIRouter, Depends\nfrom app.deps import project\nrouter = APIRouter()\n"
        "@router.put('/cases/{id}')\ndef change(id: int, p=Depends(project)): ...\n@router.get('/cases')\ndef all_cases(db=Depends(get_db)): ...\n",
        "app/deps.py": "from fastapi import Depends\ndef project(id: int, user=Depends(get_current_user)): ...\n",
    }) == {"PUT /cases/{id}": True, "GET /cases": False}


def test_flask_and_django() -> None:
    assert routes_of({
        "app.py": "from flask import Flask\nfrom shop import bp\napp = Flask(__name__)\napp.register_blueprint(bp, url_prefix='/shop')\n",
        "shop.py": "from flask import Blueprint\nbp = Blueprint('shop', __name__)\n@bp.route('/cart/<int:id>', methods=['GET', 'POST'])\n@login_required\ndef cart(id): ...\n",
    }) == {"GET /shop/cart/{id}": True, "POST /shop/cart/{id}": True}
    assert routes_of({
        "site/urls.py": "urlpatterns = [path('api/', include('blog.urls')), path('admin/', admin.site.urls)]",
        "blog/urls.py": "urlpatterns = [path('posts/<int:pk>/', views.detail)]",
    }) == {"GET /api/posts/{pk}/": False}


def test_express_mounts_and_middleware_but_no_requests_of_a_client() -> None:
    assert routes_of({
        "server.js": "const express = require('express');\nconst users = require('./routes/users');\nconst app = express();\n"
        "app.use('/api/users', requireAuth, users);\napp.get('/health', (req, res) => res.send('auth ok'));\n",
        "routes/users.js": "const router = require('express').Router();\nrouter.get('/:id', (req, res) => {});\n"
        "router.route('/').post(createUser);\naxios.get('/not/a/route', {});\nmodule.exports = router;\n",
    }) == {"GET /health": False, "GET /api/users/{id}": True, "POST /api/users": True}


def test_nextjs_nestjs_and_browser_routers() -> None:
    assert routes_of({
        "src/app/api/items/[id]/route.ts": "export async function GET(r) { return 1 }\nexport async function DELETE(r) { await auth(); }",
        "src/app/(shop)/cart/page.tsx": "export default function Cart() {}",
        "cats.controller.ts": "@Controller('cats')\nexport class Cats { @Get(':id') one() {} @UseGuards(X)\n @Post() add() {} }",
        "src/App.tsx": "<Route path=\"/login\" element={<Login />} /><Route path=\"*\" element={<X />} />",
    }) == {
        "GET /api/items/{id}": False, "DELETE /api/items/{id}": True, "GET /cart": False,
        "GET /cats/{id}": False, "POST /cats": False, "GET /login": False,
    }


def test_laravel_groups_resources_and_controllers() -> None:
    files = {
        "routes/api.php": "<?php\nRoute::post('/login', [AuthController::class, 'login']);\n"
        "Route::middleware('auth:sanctum')->prefix('v1')->group(function () {\n    Route::get('/me', [UserController::class, 'me']);\n"
        "    Route::apiResource('posts', PostController::class);\n});\n// Route::get('/old', [X::class, 'y']);\n",
        "app/Http/Controllers/UserController.php": "<?php\nclass UserController {\n  public function me() {\n    return 1;\n  }\n}\n",
        "routes/web.php": "<?php\nRoute::get('/about', fn () => view('about'));\n",
    }
    found = routes_of(files)
    assert found["POST /api/login"] is False and found["GET /api/v1/me"] is True and found["DELETE /api/v1/posts/{id}"] is True
    assert "GET /api/old" not in found and "GET /about" in found
    me = next(r for r in find_routes(files) if r.path == "/api/v1/me")
    assert (me.code_file, me.code_line, me.end_line) == ("app/Http/Controllers/UserController.php", 3, 5)


def test_plain_php_files() -> None:
    routes = find_routes({
        "index.php": "<html><form method='post'></form></html>",
        "api/save.php": "<?php header('Content-Type: application/json'); echo json_encode($_POST);",
        "includes/db.php": "<?php echo json_encode($_POST);",
        "functions.php": "<?php function x() {}",
    })
    assert [(r.method, r.path, r.kind) for r in routes] == [("POST", "/api/save.php", "api"), ("GET", "/index.php", "page")]


# --- Bug rules -------------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "bad", "good", "rule"), [
    ("a.py", "db.execute(f\"SELECT * FROM u WHERE id = {i}\")", "db.execute('SELECT * FROM u WHERE id = %s', (i,))", "sql_injection"),
    ("a.py", "db.execute(text('DELETE FROM u WHERE n = ' + name))", "db.execute(text('DELETE FROM u WHERE n = :n'), {'n': name})", "sql_injection"),
    ("a.py", "try:\n    x()\nexcept Exception:\n    pass", "try:\n    x()\nexcept KeyError:\n    pass", "hidden_error"),
    ("a.py", "try:\n    x()\nexcept:\n    pass", "try:\n    x()\nexcept Exception:  # only a courtesy\n    pass", "hidden_error"),
    ("a.py", "def f(a=[]): ...", "def f(a=None): ...", "shared_default"),
    ("a.py", "subprocess.run(cmd, shell=True)", "subprocess.run([cmd])", "shell_command"),
    ("a.py", "requests.get(u)", "requests.get(u, timeout=5)", "no_timeout"),
    ("a.py", "def f(:", "def f(): ...", "cannot_be_read"),
    ("a.js", "db.query(`SELECT * FROM u WHERE id = ${id}`)", "db.query('SELECT * FROM u WHERE id = ?', [id])", "sql_injection"),
    ("a.js", "try { x() } catch (e) {}", "try { x() } catch (e) { log(e) }", "hidden_error"),
    ("a.js", "el.innerHTML = name;", "el.innerHTML = '';", "raw_html"),
    ("a.js", "eval(code)", "// eval(code)", "code_from_text"),
    ("a.php", "$r = mysqli_query($c, \"SELECT * FROM u WHERE id = $id\");", "$s = $c->prepare(\"SELECT * FROM u WHERE id = ?\");", "sql_injection"),
    ("a.php", "$sql = 'SELECT * FROM u WHERE id = ' . $_GET['id'];", "$sql = 'SELECT * FROM u';", "sql_injection"),
    ("a.php", "echo $_GET['q'];", "echo htmlspecialchars($_GET['q']);", "raw_output"),
    ("a.php", "$h = md5($password);", "$h = password_hash($password, PASSWORD_DEFAULT);", "weak_password_hash"),
    ("a.php", "include $_GET['page'];", "include 'page.php';", "file_inclusion"),
])
def test_bug_rules_find_the_bug_and_accept_the_correction(path: str, bad: str, good: str, rule: str) -> None:
    assert rules_of(path, bad) == [rule]
    assert rules_of(path, good) == []


def test_secrets_missing_logins_and_double_routes_are_findings_without_the_secret() -> None:
    code = source({"server.js": "\n".join([
        "const app = express();", "const apiKey = 'a8f5f167f44f4964e6c998dee827110c';",
        "app.get('/me', requireAuth, me);", "app.post('/orders', create);", "app.post('/login', login);", "app.get('/me', requireAuth, me2);",
    ])})
    findings, _ = check_code(code, find_routes(code.files))
    assert [(f["rule"], f["line"]) for f in findings] == [("secret_in_code", 2), ("duplicate_route", 6), ("no_login_check", 4)]
    assert "a8f5f167" not in json.dumps(findings)


def test_test_files_are_not_checked_and_many_equal_findings_are_counted() -> None:
    assert rules_of("tests/test_a.py", "eval(x)") == []
    findings, left_out = check_code(source({"a.py": "eval(x)\n" * 40}), [])
    assert (len(findings), left_out) == (25, 15)


@pytest.mark.parametrize(("path", "unit"), [
    ("a.js", "import a "), ("a.js", "app.route('/a').get(x) "), ("a.js", "passwordpassword"), ("a.js", "\n"), ("a.jsx", "<Route "),
    ("a.js", "app.get('/a', x)\n"), ("a.js", "-----BEGIN PRIVATE KEY----- "), ("a.php", '= "select a from '), ("a.php", "echo $_GET "),
    ("routes/api.php", "Route::prefix('a')->group(function () { "), ("a.js", "://a:"),
])
def test_code_made_to_slow_the_tool_down_is_still_read_quickly(path: str, unit: str) -> None:
    text = "const app = express();\n" + unit * (40_000 // len(unit))
    began = time.monotonic()
    masked, _ = mask_secrets(text)
    code = SourceCode(files={path: masked})
    check_code(code, find_routes(code.files))
    assert time.monotonic() - began < 10  # without limits inside the patterns: minutes


# --- AI review -------------------------------------------------------------------------------


class FakeAI:
    def __init__(self, answer: object) -> None:
        self.answer, self.prompts = answer, []

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(user_prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return json.dumps(self.answer)


def _problem(**changes: object) -> dict:
    return {"file": "orders.py", "code": "total = price * amount", "severity": "high", "title": "Negative amount",
            "why": "A negative amount gives money back.", "fix": "Refuse it.", "fixed_code": "", **changes}


def test_ai_findings_count_only_when_the_quoted_code_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    ai = FakeAI({"findings": [_problem(), _problem(code="total = invented()"), _problem(file="nowhere.py"), _problem(severity="huge")]})
    code = source({"orders.py": "secret_key = 'a8f5f167f44f4964e6c998'\ndef order(price, amount):\n    total = price  *  amount\n    return total\n"})
    code.files["orders.py"] = code.files["orders.py"].replace("price  *  amount", "price * amount")
    findings, note = CodeAnalysisService(None, llm_client=ai)._ai_review(code, [], [{**_problem(), "line": 1, "rule": "x"}])
    assert [(f["file"], f["line"], f["source"]) for f in findings] == [("orders.py", 3, "ai")]
    assert note and note.startswith("3 answer(s)")
    assert "a8f5f167" not in ai.prompts[0]


def test_analysis_goes_on_when_the_ai_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.test_generator import GeminiAPIError

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    service = CodeAnalysisService(None, llm_client=FakeAI(GeminiAPIError(429, "limit reached")))
    findings, note = service._ai_review(source({"api.py": "x = 1"}), [], [])
    assert findings == [] and "limit reached" in str(note)


def test_quoted_code_may_have_other_indentation() -> None:
    text = "def f():\n    if a:\n\n        return b\n"
    assert quoted_line(text, "if a:\n    return b") == 2
    assert quoted_line(text, "if a:\n    return c") is None and quoted_line(text, "") is None


def test_the_test_writer_sees_the_declared_status_and_the_values_the_code_uses() -> None:
    files = {"shop.py": (
        "from fastapi import FastAPI, status\napp = FastAPI()\n"
        'PRICES = {\n    "tea": 4,\n    "coffee": 6,\n}\nUNUSED = {"x": 1}\n\n\n'
        '@app.post("/orders", status_code=201)\ndef create(sku: str):\n    return PRICES[sku]\n\n\n'
        '@app.put("/orders", status_code=status.HTTP_202_ACCEPTED)\ndef change():\n    return 1\n\n\n'
        '@app.get("/orders")\ndef read():\n    return 1\n'
    )}
    found = {r.method: r for r in find_routes(files)}
    assert {m: r.success_status for m, r in found.items()} == {"POST": 201, "PUT": 202, "GET": None}
    text = handler_code(found["POST"].to_dict(), files)
    assert '"coffee": 6,\n}' in text and "status_code=201" in text and text.endswith("return PRICES[sku]")
    assert "UNUSED" not in text and "HTTP_202" not in text


def test_values_are_found_in_scripts_too() -> None:
    files = {"a.js": "const KINDS = ['a', 'b'];\nconst other = 1;\napp.post('/x', (q, r) => r.json(KINDS.includes(q.body.kind)));\n"}
    route = {"file": "a.js", "line": 3, "end_line": 3}
    assert handler_code(route, files).startswith("const KINDS = ['a', 'b'];\napp.post(")
