"""Structured visual explanation payloads and tools."""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from sakkath.events.types import Topics
from sakkath.tools.registry import ToolRegistry
from sakkath.visuals.presenter import VisualPresenter, build_visual
from sakkath.visuals.tools import register_visual_tools


def test_card_is_normalized_and_trimmed():
    payload = build_visual({
        "kind": "card",
        "title": "  Photosynthesis  ",
        "subtitle": "How plants eat light",
        "text": "  Plants convert light into chemical energy.  ",
        "bullets": ["  Chlorophyll captures photons  ", "", "Water + CO2 -> glucose"],
        "ttl_s": 30,
    })
    assert payload["action"] == "show"
    assert payload["title"] == "Photosynthesis"
    assert payload["text"] == "Plants convert light into chemical energy."
    assert payload["bullets"] == [
        "Chlorophyll captures photons",
        "Water + CO2 -> glucose",
    ]
    assert payload["ttl_s"] == 30
    assert payload["id"]


def test_steps_require_content():
    with pytest.raises(ValueError, match="steps"):
        build_visual({"kind": "steps", "title": "Build it", "steps": []})


def test_bars_drop_invalid_rows_and_clamp_ttl():
    payload = build_visual({
        "kind": "bars",
        "title": "Latency",
        "bars": [
            {"label": "API", "value": 42},
            {"label": "", "value": 99},
            {"label": "DB", "value": "not-a-number"},
            {"label": "Cache", "value": 3},
        ],
        "ttl_s": 9999,
    })
    assert payload["bars"] == [
        {"label": "API", "value": 42.0},
        {"label": "Cache", "value": 3.0},
    ]
    assert payload["ttl_s"] == 600


def test_table_pads_and_truncates_rows():
    payload = build_visual({
        "kind": "table",
        "title": "Planets",
        "columns": ["Name", "Moons"],
        "rows": [["Earth", "1"], ["Mars", "2", "ignored"], ["Venus"]],
    })
    assert payload["rows"] == [
        ["Earth", "1"],
        ["Mars", "2"],
        ["Venus", ""],
    ]


def test_compare_requires_both_sides():
    with pytest.raises(ValueError, match="left and right"):
        build_visual({
            "kind": "compare",
            "title": "A vs B",
            "left": {"title": "A", "items": ["fast"]},
        })
    payload = build_visual({
        "kind": "compare",
        "title": "A vs B",
        "left": {"title": "A", "items": ["fast"]},
        "right": {"title": "B", "items": ["cheap"]},
    })
    assert payload["left"]["title"] == "A"
    assert payload["right"]["items"] == ["cheap"]


def test_formula_requires_expression():
    with pytest.raises(ValueError, match="expression"):
        build_visual({"kind": "formula", "title": "Energy"})
    payload = build_visual({
        "kind": "formula",
        "title": "Energy",
        "expression": "E = mc^2",
        "text": "Mass and energy are equivalent.",
    })
    assert payload["expression"] == "E = mc^2"


def test_diagram_normalizes_nodes_and_drops_bad_edges():
    payload = build_visual({
        "kind": "diagram",
        "title": "Request flow",
        "nodes": [
            {"id": "Browser", "title": "Browser"},
            {"id": "browser", "title": "Duplicate"},
            {"id": "api", "title": "API", "text": "Validates input"},
            {"id": "", "title": "No id"},
        ],
        "edges": [
            {"from": "browser", "to": "api", "label": "POST"},
            {"from": "api", "to": "missing"},
            {"from": "api", "to": "api"},
        ],
    })
    assert [item["id"] for item in payload["nodes"]] == ["browser", "api"]
    assert payload["nodes"][1]["text"] == "Validates input"
    assert payload["edges"] == [
        {"from": "browser", "to": "api", "label": "POST"},
    ]


def test_quiz_requires_question_options_and_answer():
    with pytest.raises(ValueError, match="question"):
        build_visual({"kind": "quiz", "title": "Quiz", "options": []})
    with pytest.raises(ValueError, match="two options"):
        build_visual({
            "kind": "quiz", "title": "Quiz", "question": "Pick one",
            "options": [{"text": "A", "correct": True}],
        })
    with pytest.raises(ValueError, match="correct"):
        build_visual({
            "kind": "quiz", "title": "Quiz", "question": "Pick one",
            "options": [{"text": "A"}, {"text": "B"}],
        })

    payload = build_visual({
        "kind": "quiz",
        "title": "Quiz",
        "question": "Which planet has the most moons?",
        "options": [
            {"text": "Earth"},
            {"text": "Saturn", "correct": True},
        ],
        "explanation": "Saturn leads with over 140 confirmed moons.",
    })
    assert payload["question"].startswith("Which planet")
    assert payload["options"][1] == {"text": "Saturn", "correct": True}
    assert "140" in payload["explanation"]


def test_image_requires_http_url():
    with pytest.raises(ValueError, match="http"):
        build_visual({
            "kind": "image", "title": "Bad", "url": "javascript:alert(1)",
        })
    with pytest.raises(ValueError, match="http"):
        build_visual({"kind": "image", "title": "Bad", "url": "file:///etc/passwd"})

    payload = build_visual({
        "kind": "image",
        "title": "Saturn",
        "url": "https://example.com/saturn.jpg",
        "alt": "Saturn and its rings",
        "credit": "NASA",
    })
    assert payload["url"] == "https://example.com/saturn.jpg"
    assert payload["alt"] == "Saturn and its rings"
    assert payload["credit"] == "NASA"


async def test_presenter_publishes_show_and_clear(bus):
    seen = []
    bus.subscribe(Topics.UI_VISUAL, lambda event: seen.append(event.data))
    presenter = VisualPresenter(bus)

    payload = await presenter.show({
        "kind": "card", "title": "Hello", "text": "World",
    })
    assert presenter.current == payload
    await presenter.clear()

    assert [item["action"] for item in seen] == ["show", "clear"]
    assert seen[0]["title"] == "Hello"
    assert presenter.current is None


def test_tools_register_with_valid_schema(bus):
    registry = ToolRegistry()
    register_visual_tools(registry, VisualPresenter(bus))

    assert {"show_visual", "clear_visual"} <= set(registry.names())
    spec = registry.get("show_visual")
    Draft202012Validator.check_schema(spec.parameters)
    assert spec.permission.name == "READ"
    assert spec.needs_confirmation_by_default is False
