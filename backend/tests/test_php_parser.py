"""V3 PHP support: real-file parse, caller map, Laravel/Symfony routes, includes, visibility.

Known limits (documented in app/php_parser.py, not tested here): no rename detection; only Laravel
`Route::*` and Symfony `#[Route]` are read; class-level prefixes are not joined; dynamic includes are
not resolved; imports make no file edges.
"""

from pathlib import Path

from app.parser import analyze_file, build_graph, is_supported, is_test_path
from app.php_parser import analyze_php_parsed

FIXTURE = Path(__file__).parent / "fixtures" / "php" / "AbstractController.php"

CONTROLLER = """<?php

namespace App\\Http\\Controllers;

use App\\Models\\User;
use Illuminate\\Support\\Facades\\Log;

require_once __DIR__ . '/helpers.php';
require_once 'config.php';
include 'views.php';

class UserController extends Controller
{
    public string $status = 'ok';
    protected int $count = 0;
    private string $secret = 'x';

    public function __construct(private User $user) {}

    public function index()
    {
        Log::info("ok");
        return $this->user->all();
    }

    public function doWork()
    {
        Log::info("ok");
    }

    private function helper($id)
    {
        return User::find($id);
    }

    public function registerRoutes()
    {
        Route::get('/users', [UserController::class, 'index']);
        Route::post('/users', 'x');
        Route::any('/health', 'y');
        Route::pattern('id', '[0-9]+');
    }

    #[Route('/symfony/{id}', methods: ['POST'])]
    public function symfony()
    {
        strlen('x');
    }
}

function global_helper($x)
{
    return strlen($x);
}

interface Contract
{
    public function run();
}

trait HasThing
{
    public function traitMethod() {}
}

enum Status: string
{
    case Active = 'active';
}
"""


def _real():
    return analyze_php_parsed("src/Controller/AbstractController.php", FIXTURE.read_text(encoding="utf-8"))


def test_real_symfony_file_yields_namespace_usings_exports_and_calls() -> None:
    """Gate 1: a real Symfony controller base class parses into namespace, usings, symbols, calls."""
    facts = _real()
    assert facts.language == "php"
    assert facts.parse_error is None
    assert facts.php_namespace == "Symfony\\Bundle\\FrameworkBundle\\Controller"
    assert len(facts.php_imports) > 20
    assert "Psr\\Container\\ContainerInterface" in facts.php_imports
    assert "Symfony\\Component\\HttpFoundation\\Response" in facts.php_imports

    symbols = {s.name: s for s in facts.symbols}
    assert symbols["AbstractController"].kind == "class"
    assert symbols["AbstractController"].exported is True
    assert symbols["setContainer"].kind == "function"
    assert symbols["setContainer"].exported is True
    assert symbols["container"].kind == "variable"

    assert "get" in facts.function_calls["addFlash"]
    assert "getSession" in facts.function_calls["addFlash"]


def test_caller_map_for_do_work() -> None:
    """Gate 2: `Log::info(...)` is recorded as the callee `info`."""
    facts = analyze_php_parsed("UserController.php", CONTROLLER)
    assert facts.function_calls["doWork"] == ["info"]
    assert facts.function_calls["index"] == ["all", "info"]
    assert facts.function_calls["helper"] == ["find"]
    assert facts.function_calls["global_helper"] == ["strlen"]


def test_laravel_and_symfony_routes() -> None:
    """Gate 3: `Route::get('/users', ...)` gives `/users`; `#[Route]` gives its method."""
    facts = analyze_php_parsed("UserController.php", CONTROLLER)
    routes = {(r.method, r.path) for r in facts.routes}
    assert routes == {
        ("GET", "/users"),
        ("POST", "/users"),
        ("ANY", "/health"),
        ("POST", "/symfony/{id}"),
    }
    assert ("GET", "/users") in routes
    labels = {s.name for s in facts.symbols}
    assert "GET /users" in labels


def test_require_once_and_include_are_captured() -> None:
    """Gate 5: literal include paths are kept; the `__DIR__` part is dropped."""
    facts = analyze_php_parsed("UserController.php", CONTROLLER)
    assert facts.php_includes == ["/helpers.php", "config.php", "views.php"]


def test_visibility_and_symbol_kinds() -> None:
    facts = analyze_php_parsed("UserController.php", CONTROLLER)
    symbols = {s.name: s for s in facts.symbols}
    assert symbols["status"].exported is True
    assert symbols["count"].exported is True  # protected counts as API in this scanner
    assert symbols["secret"].exported is False
    assert symbols["helper"].exported is False
    assert symbols["index"].exported is True
    assert symbols["__construct"].kind == "function"
    assert symbols["global_helper"].exported is True
    assert symbols["Contract"].kind == "interface"
    assert symbols["HasThing"].kind == "class"
    assert symbols["Status"].kind == "enum"


def test_dynamic_include_is_not_a_static_path() -> None:
    facts = analyze_php_parsed("dyn.php", "<?php\nrequire_once $file;\nrequire __DIR__ . '/' . $name;\n")
    assert facts.php_includes == []


def test_analyze_file_dispatches_php_and_graph_keeps_class_names() -> None:
    assert is_supported("app/Http/Controllers/UserController.php") is True
    assert is_test_path("tests/UserTest.php") is True
    facts = analyze_file("app/Http/Controllers/UserController.php", CONTROLLER)
    assert facts.language == "php" and facts.symbols and facts.function_calls

    nodes, edges, _ = build_graph({"app/Http/Controllers/UserController.php": CONTROLLER})
    assert nodes[0].language == "php"
    assert nodes[0].external_imports == [
        "App\\Models\\User",
        "Illuminate\\Support\\Facades\\Log",
        "/helpers.php",
        "config.php",
        "views.php",
    ]
    assert [e for e in edges if "#" not in e.source and "#" not in e.target] == []


def test_syntax_error_is_reported_not_raised() -> None:
    facts = analyze_php_parsed("Broken.php", "<?php\nclass Broken {\n    public function x( {\n")
    assert facts.parse_error is not None and "syntax errors" in facts.parse_error


def test_empty_php_file_is_safe() -> None:
    facts = analyze_php_parsed("Empty.php", "<?php\n")
    assert facts.symbols == [] and facts.php_imports == [] and facts.function_calls == {}
