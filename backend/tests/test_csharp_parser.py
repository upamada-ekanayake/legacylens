"""V3 C# support: real-file parse, caller map, ASP.NET routes, using forms, constructor edge case.

Known limits (documented in app/csharp_parser.py, not tested here): no rename detection; only
`[Http*]`/`[Route]` attributes are read; class-level route prefixes are not joined; imports are
namespaces, so they make no file edges.
"""

from pathlib import Path

from app.csharp_parser import analyze_csharp_parsed
from app.parser import analyze_file, build_graph, is_supported, is_test_path

FIXTURE = Path(__file__).parent / "fixtures" / "csharp" / "StringUtils.cs"

CONTROLLER = '''using System;
using static System.Math;
global using System.Text;
using Alias = System.Collections.Generic.List<string>;

namespace Demo.Api
{
    [Route("api/[controller]")]
    public class UsersController
    {
        private readonly IService _service = new Service();
        public const int Limit = 10;
        public string Name { get; set; } = "x";

        public UsersController(IService service)
        {
            _service = service;
        }

        [HttpGet("/users")]
        public IActionResult List()
        {
            Console.WriteLine("ok");
            return Ok(_service.All());
        }

        [HttpPost("items/{id}")]
        public void Create(string id)
        {
            Helper(id);
        }

        public void DoWork()
        {
            Console.WriteLine("ok");
        }

        private void Helper(string id)
        {
            _service.Save(id);
        }
    }

    internal class Hidden
    {
        public Hidden()
        {
            Console.WriteLine("built");
        }

        public void Run() { DoSomething(); }
    }

    public record Point(int X, int Y);
    public struct Box { public int Size; }
    public interface IThing { void Go(); }
}
'''


def _real():
    return analyze_csharp_parsed("Src/Newtonsoft.Json/Utilities/StringUtils.cs", FIXTURE.read_text(encoding="utf-8"))


def test_real_newtonsoft_file_yields_usings_exports_and_calls() -> None:
    """Gate 1: a real public C# utility file parses into usings, public members and calls."""
    facts = _real()
    assert facts.language == "csharp"
    assert facts.parse_error is None

    assert "System.Text" in facts.cs_imports
    assert "System.Collections.Generic" in facts.cs_imports
    assert "Newtonsoft.Json.Serialization" in facts.cs_imports

    symbols = {s.name: s for s in facts.symbols}
    assert symbols["StringUtils"].kind == "class"
    assert symbols["StringUtils"].exported is False  # `internal static class`
    assert symbols["ToCamelCase"].kind == "function"
    assert symbols["ToCamelCase"].exported is True
    assert symbols["CarriageReturnLineFeed"].kind == "constant"
    assert symbols["CarriageReturnLineFeed"].exported is True

    assert "IsNullOrEmpty" in facts.function_calls["IsNullOrEmpty"]
    assert "ToSeparatedCase" in facts.function_calls["ToSnakeCase"]


def test_caller_map_for_do_work() -> None:
    """Gate 2: `Console.WriteLine(...)` is recorded as the callee `WriteLine`."""
    facts = analyze_csharp_parsed("UsersController.cs", CONTROLLER)
    assert facts.function_calls["DoWork"] == ["WriteLine"]
    assert facts.function_calls["Create"] == ["Helper"]
    assert facts.function_calls["List"] == ["All", "Ok", "WriteLine"]
    assert facts.function_calls["Helper"] == ["Save"]


def test_aspnet_attribute_routes() -> None:
    """Gate 3: both absolute and relative attribute paths are read; class [Route] is not joined."""
    facts = analyze_csharp_parsed("UsersController.cs", CONTROLLER)
    routes = {(r.method, r.path) for r in facts.routes}
    assert routes == {("GET", "/users"), ("POST", "items/{id}")}
    assert ("ANY", "api/[controller]") not in routes
    labels = {s.name for s in facts.symbols}
    assert "GET /users" in labels and "POST items/{id}" in labels


def test_using_forms_are_captured() -> None:
    facts = analyze_csharp_parsed("UsersController.cs", CONTROLLER)
    assert facts.cs_imports == [
        "System",
        "System.Math",  # `using static System.Math;`
        "System.Text",  # `global using System.Text;`
        "System.Collections.Generic.List<string>",  # alias target
    ]


def test_public_constructor_does_not_export_an_internal_class() -> None:
    """Gate 5: the class stays internal, but the constructor is still in `function_calls`."""
    facts = analyze_csharp_parsed("UsersController.cs", CONTROLLER)
    symbols = {s.name: s for s in facts.symbols}
    assert symbols["Hidden"].kind == "class"
    assert symbols["Hidden"].exported is False
    assert facts.function_calls["Hidden"] == ["WriteLine"]
    assert facts.function_calls["Run"] == ["DoSomething"]

    assert symbols["UsersController"].exported is True  # a public class keeps its flag
    assert symbols["UsersController"].kind == "class"
    assert symbols["Limit"].kind == "constant"
    assert symbols["Name"].kind == "variable"
    assert symbols["Helper"].exported is False
    assert symbols["Point"].kind == "class" and symbols["Point"].exported is True
    assert symbols["Box"].kind == "class" and symbols["IThing"].kind == "interface"


def test_analyze_file_dispatches_csharp_and_graph_keeps_namespaces() -> None:
    assert is_supported("src/Program.cs") is True
    assert is_test_path("tests/ApiTests.cs") is True
    facts = analyze_file("src/UsersController.cs", CONTROLLER)
    assert facts.language == "csharp" and facts.symbols and facts.function_calls

    nodes, edges, _ = build_graph({"src/UsersController.cs": CONTROLLER})
    assert nodes[0].language == "csharp"
    assert nodes[0].external_imports == [
        "System",
        "System.Math",
        "System.Text",
        "System.Collections.Generic.List<string>",
    ]
    assert [e for e in edges if "#" not in e.source and "#" not in e.target] == []


def test_syntax_error_is_reported_not_raised() -> None:
    facts = analyze_csharp_parsed("Broken.cs", "public class Broken {\n    void X( {\n")
    assert facts.parse_error is not None and "syntax errors" in facts.parse_error


def test_empty_csharp_file_is_safe() -> None:
    facts = analyze_csharp_parsed("Empty.cs", "")
    assert facts.symbols == [] and facts.cs_imports == [] and facts.function_calls == {}
