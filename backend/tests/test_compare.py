"""V3: external dependency nodes (db/config) and the public-API breaking-change check."""

from app.compare import compare_snapshots
from app.graph_engine import compute_blast_radius
from app.models import GraphPayload
from app.parser import build_graph, config_keys, sql_tables


def _graph(files: dict[str, str]) -> GraphPayload:
    nodes, edges, cycles = build_graph(files)
    return GraphPayload(source_type="github", repo_name="t/x", nodes=nodes, edges=edges, cycles=cycles)


def test_sql_and_config_nodes_with_uses_edges() -> None:
    graph = _graph(
        {
            "api/orders.py": (
                'import os\n'
                'DB_HOST = os.getenv("DB_HOST")\n'
                'QUERY = "SELECT id, total FROM users WHERE id = %s"\n'
                'INSERT = "INSERT INTO order_items (id) VALUES (1)"\n'
            ),
            "web/client.ts": "const host = process.env.DB_HOST;\nconst mode = process.env['APP_MODE'];\n",
        }
    )
    by_id = {n.id: n for n in graph.nodes}
    assert by_id["db:users"].node_type == "db_table" and by_id["db:users"].kind == "dependency"
    assert by_id["db:order_items"].node_type == "db_table"
    assert by_id["config:DB_HOST"].node_type == "config_key"
    assert by_id["config:APP_MODE"].node_type == "config_key"

    uses = {(e.source, e.target) for e in graph.edges if e.relation == "uses"}
    assert ("api/orders.py", "db:users") in uses
    assert ("api/orders.py", "config:DB_HOST") in uses
    assert ("web/client.ts", "config:APP_MODE") in uses


def test_external_nodes_never_count_as_dependent_files() -> None:
    nodes, edges, _ = build_graph({"a.py": 'X = "SELECT * FROM users"\n', "b.py": "import a\n"})
    report = compute_blast_radius("a.py", nodes, edges)
    assert report.direct_impacts == ["b.py"]
    assert "db:users" not in report.direct_impacts


def test_python_from_import_is_not_read_as_sql() -> None:
    assert sql_tables("from requests import get\nfrom pkg import models\n") == set()
    assert sql_tables('q = "SELECT a FROM users"\n') == {"users"}


def test_config_keys_cover_python_js_and_java_forms() -> None:
    keys = config_keys(
        'os.getenv("A")\nos.environ["B"]\nprocess.env.C\nprocess.env["D"]\nSystem.getenv("E")\n'
    )
    assert keys == {"A", "B", "C", "D", "E"}


def test_compare_reports_removed_export_and_its_importers() -> None:
    before = _graph({"pkg/a.py": "def helper():\n    return 1\n\ndef kept():\n    return 2\n", "pkg/b.py": "from pkg.a import helper, kept\n"})
    after = _graph({"pkg/a.py": "X = 1\n\ndef kept():\n    return 2\n", "pkg/b.py": "from pkg.a import helper, kept\n"})

    report = compare_snapshots(before, after, "a" * 40, "b" * 40)
    assert [(c.removed_symbol, c.defined_in, c.broken_importers) for c in report.changes] == [
        ("helper", "pkg/a.py", ["pkg/b.py"])
    ]
    assert "removed" in report.note and "1 importer" in report.note


def test_compare_reports_deleted_file_exports() -> None:
    before = _graph({"a.py": "def one():\n    ...\n", "b.py": "from a import one\n"})
    after = _graph({"b.py": "import a\n"})
    report = compare_snapshots(before, after, "a" * 40, "b" * 40)
    assert [c.removed_symbol for c in report.changes] == ["one"]
    assert report.changes[0].broken_importers == ["b.py"]


def test_compare_without_changes_is_empty() -> None:
    same = _graph({"a.py": "def one():\n    ...\n"})
    report = compare_snapshots(same, same, "a" * 40, "a" * 40)
    assert report.changes == [] and report.note == "No exported symbol was removed."
