"""Dependency-free SVG renderer for the workspace schema graph (Phase 03).

The renderer turns table nodes and relationship edges into a self-contained,
deterministic SVG: no JavaScript, CDN or Graphviz binary is needed, so the
same markup works in the Streamlit UI, the API and tests. Sensitive or
needs-review columns are coloured rather than exposing any values.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from html import escape
from typing import Any

import networkx as nx

MAX_VISIBLE_COLUMNS = 12
BOX_WIDTH = 244.0
BOX_RADIUS = 10.0
HEADER_HEIGHT = 46.0
COLUMN_ROW_HEIGHT = 18.0
CARD_BOTTOM_PADDING = 8.0
CANVAS_MARGIN = 32.0
LEGEND_HEIGHT = 30.0

_EDGE_STYLES: dict[str, dict[str, str]] = {
    "approved": {"stroke": "#15803d", "dash": "", "width": "2.4"},
    "proposed": {"stroke": "#2563eb", "dash": "6 4", "width": "2"},
    "ambiguous": {"stroke": "#d97706", "dash": "7 4", "width": "2.2"},
    "rejected": {"stroke": "#94a3b8", "dash": "2 5", "width": "1.6"},
}


@dataclass(frozen=True, slots=True)
class RenderColumn:
    name: str
    inferred_type: str
    is_candidate_key: bool = False
    is_approved_key: bool = False
    sensitivity: str = "none"


@dataclass(frozen=True, slots=True)
class RenderNode:
    id: str
    title: str
    subtitle: str
    columns: tuple[RenderColumn, ...]


@dataclass(frozen=True, slots=True)
class RenderEdge:
    id: str
    source_id: str
    target_id: str
    source_column: str
    target_column: str
    cardinality: str
    join_type: str
    status: str
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class _Box:
    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2, self.y + self.height / 2)


def _edge_style(edge: RenderEdge) -> str:
    if edge.status == "rejected":
        return "rejected"
    if edge.status == "approved":
        return "approved"
    if edge.ambiguous:
        return "ambiguous"
    return "proposed"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _box_height(node: RenderNode) -> float:
    visible = min(len(node.columns), MAX_VISIBLE_COLUMNS)
    extra = 1 if len(node.columns) > MAX_VISIBLE_COLUMNS else 0
    return HEADER_HEIGHT + (visible + extra) * COLUMN_ROW_HEIGHT + CARD_BOTTOM_PADDING


def _layout(
    nodes: list[RenderNode], edges: list[RenderEdge], width: float, height: float
) -> dict[str, _Box]:
    if len(nodes) == 1:
        positions: dict[str, tuple[float, float]] = {nodes[0].id: (0.5, 0.5)}
    else:
        graph: nx.Graph[Any, Any, Any] = nx.Graph()
        for node in nodes:
            graph.add_node(node.id)
        node_ids = {node.id for node in nodes}
        for edge in edges:
            if edge.source_id in node_ids and edge.target_id in node_ids:
                graph.add_edge(edge.source_id, edge.target_id)
        raw = nx.spring_layout(graph, seed=17, iterations=120, k=1.8 / math.sqrt(len(nodes)))
        xs = [float(point[0]) for point in raw.values()]
        ys = [float(point[1]) for point in raw.values()]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        positions = {}
        for node_id, point in raw.items():
            nx_pos = (float(point[0]) - min_x) / (max_x - min_x) if max_x > min_x else 0.5
            ny_pos = (float(point[1]) - min_y) / (max_y - min_y) if max_y > min_y else 0.5
            positions[str(node_id)] = (nx_pos, ny_pos)

    heights = {node.id: _box_height(node) for node in nodes}
    max_height = max(heights.values()) if heights else 0.0
    usable_width = width - 2 * CANVAS_MARGIN - BOX_WIDTH
    top = CANVAS_MARGIN + LEGEND_HEIGHT + 12
    usable_height = height - top - CANVAS_MARGIN - max_height
    boxes: dict[str, _Box] = {}
    for node in nodes:
        nx_pos, ny_pos = positions[node.id]
        center_x = CANVAS_MARGIN + BOX_WIDTH / 2 + usable_width * nx_pos
        center_y = top + max_height / 2 + usable_height * ny_pos
        boxes[node.id] = _Box(
            x=center_x - BOX_WIDTH / 2,
            y=center_y - heights[node.id] / 2,
            width=BOX_WIDTH,
            height=heights[node.id],
        )
    return boxes


def _boundary_point(box: _Box, toward_x: float, toward_y: float) -> tuple[float, float]:
    cx, cy = box.center
    dx = toward_x - cx
    dy = toward_y - cy
    if dx == 0 and dy == 0:
        return (cx, cy)
    half_w = box.width / 2 + 4
    half_h = box.height / 2 + 4
    scale_x = half_w / abs(dx) if abs(dx) > 1e-9 else math.inf
    scale_y = half_h / abs(dy) if abs(dy) > 1e-9 else math.inf
    scale = min(scale_x, scale_y)
    return (cx + dx * scale, cy + dy * scale)


def _render_node(node: RenderNode, box: _Box) -> str:
    parts: list[str] = [
        f'<g class="node" data-table-id="{escape(node.id)}">',
        f"<title>{escape(node.title)} — {escape(node.subtitle)}</title>",
        (
            f'<rect x="{box.x:.1f}" y="{box.y:.1f}" width="{box.width:.1f}" '
            f'height="{box.height:.1f}" rx="{BOX_RADIUS}" fill="#ffffff" '
            'stroke="#475569" stroke-width="1.4"/>'
        ),
    ]
    r = BOX_RADIUS
    x, y, w = box.x, box.y, box.width
    header_path = (
        f"M {x + r:.1f},{y:.1f} H {x + w - r:.1f} Q {x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} "
        f"V {y + HEADER_HEIGHT:.1f} H {x:.1f} V {y + r:.1f} Q {x:.1f},{y:.1f} {x + r:.1f},{y:.1f} Z"
    )
    parts.append(f'<path d="{header_path}" fill="#1e293b"/>')
    parts.append(
        f'<text class="node-title" x="{x + 12:.1f}" y="{y + 20:.1f}" fill="#ffffff" '
        f'font-size="13" font-weight="700">{escape(_truncate(node.title, 30))}</text>'
    )
    parts.append(
        f'<text class="node-subtitle" x="{x + 12:.1f}" y="{y + 36:.1f}" fill="#cbd5e1" '
        f'font-size="10">{escape(_truncate(node.subtitle, 44))}</text>'
    )

    row_y = y + HEADER_HEIGHT + 5
    visible = node.columns[:MAX_VISIBLE_COLUMNS]
    for column in visible:
        baseline = row_y + COLUMN_ROW_HEIGHT - 5
        if column.is_approved_key:
            badge, badge_fill = "PK", "#b45309"
        elif column.is_candidate_key:
            badge, badge_fill = "K", "#64748b"
        else:
            badge, badge_fill = "", ""
        if badge:
            parts.append(
                f'<text x="{x + 12:.1f}" y="{baseline:.1f}" fill="{badge_fill}" '
                f'font-size="9" font-weight="700">{badge}</text>'
            )
        name_fill = "#0f172a"
        marker = ""
        if column.sensitivity == "sensitive":
            name_fill = "#b91c1c"
            marker = " [sensitive]"
        elif column.sensitivity == "needs_review":
            name_fill = "#b45309"
            marker = " [review]"
        parts.append(
            f'<text class="column-name" x="{x + 38:.1f}" y="{baseline:.1f}" '
            f'fill="{name_fill}" font-size="11">{escape(_truncate(column.name, 22))}'
            f"{escape(marker)}</text>"
        )
        parts.append(
            f'<text x="{x + w - 10:.1f}" y="{baseline:.1f}" fill="#64748b" '
            f'font-size="9.5" text-anchor="end">{escape(column.inferred_type)}</text>'
        )
        row_y += COLUMN_ROW_HEIGHT
    if len(node.columns) > MAX_VISIBLE_COLUMNS:
        baseline = row_y + COLUMN_ROW_HEIGHT - 5
        parts.append(
            f'<text x="{x + 12:.1f}" y="{baseline:.1f}" fill="#64748b" font-size="10">'
            f"+{len(node.columns) - MAX_VISIBLE_COLUMNS} more columns</text>"
        )
    parts.append("</g>")
    return "\n".join(parts)


def _render_edge(
    edge: RenderEdge, boxes: dict[str, _Box], parallel_index: int, parallel_count: int
) -> str | None:
    source_box = boxes.get(edge.source_id)
    target_box = boxes.get(edge.target_id)
    if source_box is None or target_box is None:
        return None
    style_name = _edge_style(edge)
    style = _EDGE_STYLES[style_name]
    source_center = source_box.center
    target_center = target_box.center
    start = _boundary_point(source_box, *target_center)
    end = _boundary_point(target_box, *source_center)
    dx = target_center[0] - source_center[0]
    dy = target_center[1] - source_center[1]
    length = math.hypot(dx, dy) or 1.0
    perp_x = -dy / length
    perp_y = dx / length
    offset = (parallel_index - (parallel_count - 1) / 2) * 36.0
    mid_x = (start[0] + end[0]) / 2
    mid_y = (start[1] + end[1]) / 2
    control_x = mid_x + perp_x * offset * 2
    control_y = mid_y + perp_y * offset * 2
    label_x = 0.25 * start[0] + 0.5 * control_x + 0.25 * end[0]
    label_y = 0.25 * start[1] + 0.5 * control_y + 0.25 * end[1]

    title = (
        f"{edge.source_column} → {edge.target_column} · {edge.cardinality} · "
        f"{edge.join_type} join · {edge.status}"
        + (" · ambiguous" if edge.ambiguous and edge.status != "rejected" else "")
    )
    first_line = f"{_truncate(edge.source_column, 20)} → {_truncate(edge.target_column, 20)}"
    second_line = f"{edge.status} · {edge.cardinality} · {edge.join_type}"
    if edge.ambiguous and edge.status != "rejected":
        second_line += " · ambiguous"
    label_width = max(len(first_line), len(second_line)) * 6.2 + 16
    label_height = 34.0
    dash = f' stroke-dasharray="{style["dash"]}"' if style["dash"] else ""
    opacity = ' opacity="0.78"' if edge.status == "rejected" else ""
    return "\n".join(
        [
            (
                f'<g class="edge edge-{style_name}" data-relationship-id="{escape(edge.id)}" '
                f'data-status="{escape(edge.status)}"{opacity}>'
            ),
            f"<title>{escape(title)}</title>",
            (
                f'<path d="M {start[0]:.1f},{start[1]:.1f} Q {control_x:.1f},{control_y:.1f} '
                f'{end[0]:.1f},{end[1]:.1f}" fill="none" stroke="{style["stroke"]}" '
                f'stroke-width="{style["width"]}"{dash} marker-end="url(#arrow-{style_name})"/>'
            ),
            (
                f'<rect x="{label_x - label_width / 2:.1f}" y="{label_y - label_height / 2:.1f}" '
                f'width="{label_width:.1f}" height="{label_height:.1f}" rx="6" '
                'fill="#ffffff" fill-opacity="0.92" stroke="#cbd5e1" stroke-width="0.8"/>'
            ),
            (
                f'<text x="{label_x:.1f}" y="{label_y - 3:.1f}" text-anchor="middle" '
                f'fill="#0f172a" font-size="10.5">{escape(first_line)}</text>'
            ),
            (
                f'<text x="{label_x:.1f}" y="{label_y + 10:.1f}" text-anchor="middle" '
                f'fill="{style["stroke"]}" font-size="9.5">{escape(second_line)}</text>'
            ),
            "</g>",
        ]
    )


def _legend() -> str:
    entries = [
        ("approved", "approved"),
        ("proposed", "proposed"),
        ("ambiguous", "ambiguous candidate"),
        ("rejected", "rejected"),
    ]
    parts = ['<g class="legend">']
    x = 20.0
    y = 24.0
    for style_name, label in entries:
        style = _EDGE_STYLES[style_name]
        dash = f' stroke-dasharray="{style["dash"]}"' if style["dash"] else ""
        parts.append(
            f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x + 24:.1f}" y2="{y:.1f}" '
            f'stroke="{style["stroke"]}" stroke-width="{style["width"]}"{dash}/>'
        )
        parts.append(
            f'<text x="{x + 30:.1f}" y="{y + 3.5:.1f}" fill="#334155" font-size="11">'
            f"{escape(label)}</text>"
        )
        x += 40 + len(label) * 6.6
    parts.append(
        f'<text x="{x + 8:.1f}" y="{y + 3.5:.1f}" fill="#64748b" font-size="10.5">'
        "PK = approved key · K = candidate key · red = sensitive · amber = needs review</text>"
    )
    parts.append("</g>")
    return "\n".join(parts)


def render_schema_svg(
    nodes: list[RenderNode] | tuple[RenderNode, ...],
    edges: list[RenderEdge] | tuple[RenderEdge, ...],
) -> str:
    """Render the schema graph as a standalone SVG string."""
    legend_width = 760.0
    font_style = (
        "<style>text { font-family: -apple-system, BlinkMacSystemFont, "
        "'Segoe UI', sans-serif; }</style>"
    )
    if not nodes:
        width, height = 720.0, 220.0
        return "\n".join(
            [
                (
                    f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" '
                    f'height="{height:.0f}" viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
                    'aria-label="MindWeave schema graph" class="schema-graph">'
                ),
                font_style,
                f'<rect width="{width:.0f}" height="{height:.0f}" fill="#f8fafc"/>',
                (
                    f'<text x="{width / 2:.0f}" y="{height / 2:.0f}" text-anchor="middle" '
                    'fill="#475569" font-size="14">'
                    "No tables yet — upload a dataset version to build the schema graph.</text>"
                ),
                "</svg>",
            ]
        )

    node_list = list(nodes)
    edge_list = list(edges)
    width = max(960.0, legend_width + 40.0, len(node_list) * 300.0)
    tallest = max(_box_height(node) for node in node_list)
    height = max(560.0, tallest * 2 + 240.0, len(node_list) * 180.0)
    boxes = _layout(node_list, edge_list, width, height)

    def _pair_key(edge: RenderEdge) -> tuple[str, str]:
        return (
            (edge.source_id, edge.target_id)
            if edge.source_id <= edge.target_id
            else (edge.target_id, edge.source_id)
        )

    pair_counts: dict[tuple[str, str], int] = defaultdict(int)
    for edge in edge_list:
        pair_counts[_pair_key(edge)] += 1
    pair_seen: dict[tuple[str, str], int] = defaultdict(int)

    edge_parts: list[str] = []
    for edge in edge_list:
        pair_key = _pair_key(edge)
        index = pair_seen[pair_key]
        pair_seen[pair_key] += 1
        rendered = _render_edge(edge, boxes, index, pair_counts[pair_key])
        if rendered is not None:
            edge_parts.append(rendered)

    markers = []
    for style_name, style in _EDGE_STYLES.items():
        markers.append(
            f'<marker id="arrow-{style_name}" viewBox="0 0 8 6" refX="7.5" refY="3" '
            'markerWidth="8" markerHeight="6" orient="auto" markerUnits="userSpaceOnUse">'
            f'<path d="M 0,0 L 8,3 L 0,6 Z" fill="{style["stroke"]}"/></marker>'
        )

    parts = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
            'aria-label="MindWeave schema graph" class="schema-graph">'
        ),
        font_style,
        "<defs>",
        *markers,
        "</defs>",
        f'<rect width="{width:.0f}" height="{height:.0f}" fill="#f8fafc"/>',
        _legend(),
        '<g class="edges">',
        *edge_parts,
        "</g>",
        '<g class="nodes">',
        *[_render_node(node, boxes[node.id]) for node in node_list],
        "</g>",
        "</svg>",
    ]
    return "\n".join(parts)
