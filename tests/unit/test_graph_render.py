"""Unit tests for the dependency-free SVG schema graph renderer."""

from __future__ import annotations

from xml.etree import ElementTree as ET

from mindweave.ingestion.graph_render import (
    RenderColumn,
    RenderEdge,
    RenderNode,
    render_schema_svg,
)


def _node(
    node_id: str,
    title: str = "employees.Employees",
    *,
    columns: list[RenderColumn] | None = None,
    subtitle: str = "v1 · 3 rows",
) -> RenderNode:
    if columns is None:
        columns = [
            RenderColumn("employee_id", "string", is_candidate_key=True, is_approved_key=True),
            RenderColumn(
                "department_id", "string", is_candidate_key=False, sensitivity="sensitive"
            ),
            RenderColumn("notes", "string", sensitivity="needs_review"),
            RenderColumn("active", "boolean"),
        ]
    return RenderNode(id=node_id, title=title, subtitle=subtitle, columns=tuple(columns))


def _edge(
    edge_id: str,
    source: str,
    target: str,
    *,
    status: str = "approved",
    ambiguous: bool = False,
    source_column: str = "department_id",
    target_column: str = "department_id",
) -> RenderEdge:
    return RenderEdge(
        id=edge_id,
        source_id=source,
        target_id=target,
        source_column=source_column,
        target_column=target_column,
        cardinality="many_to_one",
        join_type="left",
        status=status,
        ambiguous=ambiguous,
    )


def test_empty_graph_renders_a_helpful_valid_svg() -> None:
    svg = render_schema_svg([], [])
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert root.attrib["class"] == "schema-graph"
    assert "No tables yet" in svg
    assert "dataset version" in svg


def test_nodes_columns_keys_and_sensitivity_markers_render() -> None:
    svg = render_schema_svg([_node("t1")], [])
    root = ET.fromstring(svg)
    assert root.attrib["width"] == "960"
    assert 'data-table-id="t1"' in svg
    assert "employees.Employees" in svg
    assert "v1 · 3 rows" in svg
    assert ">PK<" in svg
    assert ">K<" not in svg  # the only candidate key is already approved
    assert "employee_id" in svg
    assert "department_id" in svg
    assert "sensitive]" in svg
    assert "review]" in svg
    assert 'font-size="9.5"' in svg
    assert "boolean" in svg
    # legend explains the markers
    assert "PK = approved key" in svg
    assert "K = candidate key" in svg


def test_unapproved_candidate_key_and_many_columns_are_truncated() -> None:
    columns = [
        RenderColumn(f"column_{index:02d}", "string", is_candidate_key=(index == 0))
        for index in range(15)
    ]
    svg = render_schema_svg([_node("wide", columns=columns)], [])
    ET.fromstring(svg)
    assert "column_00" in svg
    assert "column_11" in svg
    assert "column_12" not in svg
    assert "column_14" not in svg
    assert "+3 more columns" in svg
    assert ">K<" in svg


def test_edges_render_with_status_styles_labels_and_markers() -> None:
    nodes = [
        _node("emp", "employees.Employees"),
        _node("dep", "departments.Departments"),
        _node("arc", "archive.ArchiveDepartments"),
        _node("ext", "external.Vendors"),
    ]
    edges = [
        _edge("r1", "emp", "dep", status="approved"),
        _edge(
            "r2",
            "emp",
            "arc",
            status="proposed",
            ambiguous=True,
            source_column="department_id",
            target_column="department_id",
        ),
        _edge("r3", "dep", "arc", status="rejected", target_column="archived_id"),
        _edge("r4", "dep", "ext", status="proposed", source_column="vendor_id"),
    ]
    svg = render_schema_svg(nodes, edges)
    ET.fromstring(svg)
    assert 'class="edge edge-approved" data-relationship-id="r1" data-status="approved"' in svg
    assert 'class="edge edge-ambiguous" data-relationship-id="r2" data-status="proposed"' in svg
    assert 'class="edge edge-rejected" data-relationship-id="r3" data-status="rejected"' in svg
    assert 'class="edge edge-proposed" data-relationship-id="r4" data-status="proposed"' in svg
    assert "department_id → department_id" in svg
    assert "approved · many_to_one · left" in svg
    assert "proposed · many_to_one · left · ambiguous" in svg
    assert "rejected · many_to_one · left" in svg
    for style in ("approved", "proposed", "ambiguous", "rejected"):
        assert f'id="arrow-{style}"' in svg
        assert f'marker-end="url(#arrow-{style})"' in svg
    assert '<g class="edges">' in svg
    assert '<g class="nodes">' in svg
    # edges are drawn below nodes
    assert svg.index('<g class="edges">') < svg.index('<g class="nodes">')


def test_rejected_ambiguous_edge_uses_rejected_style() -> None:
    nodes = [_node("a"), _node("b", "departments.Departments")]
    edge = _edge("r", "a", "b", status="rejected", ambiguous=True)
    svg = render_schema_svg(nodes, [edge])
    ET.fromstring(svg)
    assert 'class="edge edge-rejected"' in svg
    assert "ambiguous" not in svg.split('data-relationship-id="r"')[1].split("</g>")[0]


def test_parallel_edges_between_same_tables_are_both_drawn() -> None:
    nodes = [
        _node("emp", "employees.Employees"),
        _node("dep", "departments.Departments"),
    ]
    edges = [
        _edge("r1", "emp", "dep", status="approved", source_column="department_id"),
        _edge("r2", "emp", "dep", status="approved", source_column="manager_department_id"),
    ]
    svg = render_schema_svg(nodes, edges)
    ET.fromstring(svg)
    assert "department_id → department_id" in svg
    assert "manager_department_id → department_id" in svg
    assert svg.count('class="edge edge-') == 2
    assert svg.count("marker-end=") == 2


def test_unknown_edge_endpoints_are_skipped() -> None:
    edge = _edge("r1", "emp", "missing", status="approved")
    svg = render_schema_svg([_node("emp")], [edge])
    ET.fromstring(svg)
    assert "data-relationship-id" not in svg


def test_user_text_is_xml_escaped() -> None:
    node = _node(
        "t1",
        title='<script>alert("x")</script> & "quoted"',
        columns=[RenderColumn("<b>col</b>", "string")],
        subtitle="a < b > c",
    )
    edge = _edge("r1", "t1", "t1", status="approved", source_column="<x>", target_column="&y")
    svg = render_schema_svg([node], [edge])
    ET.fromstring(svg)  # must stay well-formed XML
    assert "<script>" not in svg
    assert "<b>col</b>" not in svg
    assert "&lt;script&gt;" in svg
    assert "&lt;b&gt;col&lt;/b&gt;" in svg
    assert "&lt;x&gt; → &amp;y" in svg


def test_rendering_is_deterministic() -> None:
    nodes = [
        _node("a", "a.Alpha"),
        _node("b", "b.Beta"),
        _node("c", "c.Gamma"),
        _node("d", "d.Delta"),
    ]
    edges = [
        _edge("r1", "a", "b"),
        _edge("r2", "b", "c", status="proposed"),
        _edge("r3", "c", "d", status="rejected"),
        _edge("r4", "d", "a", status="proposed", ambiguous=True),
    ]
    first = render_schema_svg(nodes, edges)
    second = render_schema_svg(nodes, edges)
    assert first == second
    ET.fromstring(first)
    # all four nodes and edges are present
    for node_id in ("a", "b", "c", "d"):
        assert f'data-table-id="{node_id}"' in first
    for rel_id in ("r1", "r2", "r3", "r4"):
        assert f'data-relationship-id="{rel_id}"' in first
