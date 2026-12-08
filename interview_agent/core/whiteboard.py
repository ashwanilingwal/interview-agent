"""Reads a drawing saved from Excalidraw (the .excalidraw file) and reduces it to what an
interviewer needs: the labelled boxes, which box points to which, and loose notes.

Pure: takes parsed JSON, returns a small summary. Positions, colours and styles are dropped.
"""

from __future__ import annotations

import re
from typing import TypedDict

MAX_COMPONENTS = 60
MAX_CONNECTIONS = 80
MAX_NOTES = 20
LABEL_MAX = 60

SHAPES = {"rectangle", "ellipse", "diamond", "image", "frame", "embeddable"}


class BoardSummary(TypedDict):
    components: list[str]
    connections: list[str]  # "A -> B" or "A -> B (label)"
    notes: list[str]  # text that is not inside a shape or on an arrow
    looseArrows: int  # arrows that do not join two shapes; usually a sloppy diagram


def _clip(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:LABEL_MAX]


def _bound_id(element: dict, key: str) -> str:
    binding = element.get(key)
    return str(binding.get("elementId") or "") if isinstance(binding, dict) else ""


def summarise_scene(scene: object) -> tuple[BoardSummary | None, str | None]:
    """Returns (board, None), or (None, error) when the JSON is not an Excalidraw scene."""
    elements = scene.get("elements") if isinstance(scene, dict) else None
    if not isinstance(elements, list):
        return None, 'Not an Excalidraw file: no "elements" list.'
    live = [e for e in elements if isinstance(e, dict) and e.get("isDeleted") is not True]

    # Text bound to a shape or arrow is that element's label.
    label_of: dict[str, str] = {}
    notes: list[str] = []
    for e in live:
        if e.get("type") != "text":
            continue
        text = _clip(e.get("text"))
        if not text:
            continue
        if isinstance(e.get("containerId"), str):
            label_of[e["containerId"]] = text
        else:
            notes.append(text)

    name_of: dict[str, str] = {}
    unnamed = 0
    for e in live:
        if not isinstance(e.get("id"), str) or e.get("type") not in SHAPES:
            continue
        if e["id"] in label_of:
            name_of[e["id"]] = label_of[e["id"]]
        else:
            unnamed += 1
            name_of[e["id"]] = f"unlabelled {e['type']} {unnamed}"

    connections: list[str] = []
    loose_arrows = 0
    for e in live:
        if e.get("type") not in ("arrow", "line"):
            continue
        start = name_of.get(_bound_id(e, "startBinding"))
        end = name_of.get(_bound_id(e, "endBinding"))
        if not start or not end:
            if e.get("type") == "arrow":
                loose_arrows += 1
            continue
        label = label_of.get(e["id"]) if isinstance(e.get("id"), str) else None
        connections.append(f"{start} -> {end}" + (f" ({label})" if label else ""))

    return {
        "components": list(name_of.values())[:MAX_COMPONENTS],
        "connections": connections[:MAX_CONNECTIONS],
        "notes": notes[:MAX_NOTES],
        "looseArrows": loose_arrows,
    }, None


def board_as_text(board: BoardSummary) -> str:
    """The summary as plain lines, so component names and arrows can be quoted as evidence."""
    return "\n".join([*board["components"], *board["connections"], *board["notes"]])
