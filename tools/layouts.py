#!/usr/bin/env python3
"""Shared layouts: pages and profiles people share from DeckHost.

    python3 tools/layouts.py check [files…]        # the layouts (all when none are given)
    python3 tools/layouts.py summary <file>         # what a layout uses and runs, as Markdown for the reviewer
    python3 tools/layouts.py from-issue <number>    # write layouts/<id>.json from an issue's text, which is in
                                                    # the ISSUE_BODY environment variable; prints the file
    python3 tools/layouts.py build <output.json>    # every layout in the one file DeckHost reads

DeckHost takes out what is private before it makes a layout, and shows people what is in one before they add it.
This checks both again, because anyone can write an issue.
"""

import base64
import binascii
import json
import os
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
LAYOUTS = ROOT / "layouts"
FORMAT = "deckhost-layout"
VERSION = 1
CODE = re.compile(r"DHL1:([A-Za-z0-9_\-\s]+)")
LARGEST = 512 * 1024
LARGEST_ICON = 16 * 1024
MOST_LAYOUTS = 50
ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,79}$")
ICON = re.compile(r"^icons/[A-Za-z0-9_-]{1,60}/[A-Za-z0-9_-]{1,80}\.svg$")
KNOWN = {"format", "version", "id", "name", "author", "description", "madeOn", "device", "columns", "layouts", "sharedWorkflows", "icons"}
SYSTEMS = {"windows", "macos", "linux"}
NOT_TEXTS = ("iconPath", ".pluginId", ".actionId", ".id")  # names of things, not what someone wrote
LENGTHS = {"name": 60, "author": 60, "description": 500, "device": 80}

OUTSIDE = {f"deckhost.plugin.system:system.{action}" for action in ("command", "launch", "open", "http", "type-text")}
OWN_PLUGINS = {"deckhost.plugin.builtin", "deckhost.plugin.media", "deckhost.plugin.system"}
SHAPES = {"svg", "g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "lineargradient",
          "radialgradient", "stop", "clippath", "mask", "use", "title", "desc"}

# The same as DeckHost's PrivateText, without the names of the user and the computer.
PROGRAMS = re.compile(r"(?<![A-Za-z0-9])C:[\\/](Program Files( \(x86\))?|Windows)(?=[\\/])|(?<![\w.:/])/var/lib/(flatpak|snapd)(?=/)", re.I)
PRIVATE = {
    "a folder of someone's computer": re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[^\\\s]|(?<![\w/.])~[\\/]|(?<![\w.:/])/(home|users|root|mnt|media|volumes|private|run|var|tmp)/|file:", re.I),
    "an e-mail address": re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    "an address in a home network": re.compile(r"(?<![\d.])(10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(?![\d.])|://[\w-]+\.(local|lan|home|internal)\b", re.I),
    "a password, key or token": re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z_-]*\d)(?=[\d_-]*[A-Za-z])[A-Za-z0-9_-]{24,}|eyJ[\w-]{10,}\.[\w-]+|://[^/\s:@]+:[^/\s@]+@|[?&][^=&\s]*(key|token|secret|sig|auth|password)[^=&\s]*=", re.I),
}


class LayoutError(Exception):
    """Something the person who shared it can read."""


def load(path: pathlib.Path) -> dict:
    with path.open(encoding="utf-8") as file:
        return json.load(file)


# ---------------------------------------------------------------- reading an issue


def unpack(text: str, pattern: re.Pattern = CODE, what: str = "layout") -> dict:
    """What is packed in a text with a DHL1: code (tools/devices.py has a code of its own)."""
    match = pattern.search(text)
    if match is None:
        raise LayoutError(f"There is no {what} in it. Copy it in DeckHost with Share on GitHub, and paste all of it in the field {what.capitalize()}.")
    unreadable = f"The {what} can't be read. Paste it again, all of it."
    code = re.sub(r"\s", "", match.group(1))
    try:
        unzip = zlib.decompressobj()
        data = unzip.decompress(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)), LARGEST + 1)
        if len(data) > LARGEST:
            raise LayoutError(f"The {what} is too large.")
        if not unzip.eof:
            raise LayoutError(f"A part of the {what} is missing. Paste all of it.")
        packed = json.loads(data.decode("utf-8"))
    except (zlib.error, binascii.Error, ValueError, RecursionError) as error:
        raise LayoutError(unreadable) from error
    if not isinstance(packed, dict):
        raise LayoutError(unreadable)
    return packed


def fields(body: str) -> dict[str, str]:
    """An issue form's answers by their label."""
    parts = re.split(r"^### (.+?)\s*$", body.replace("\r\n", "\n"), flags=re.M)
    answers = {label.strip(): text.strip() for label, text in zip(parts[1::2], parts[2::2])}
    return {label: "" if text == "_No response_" else text for label, text in answers.items()}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50].strip("-") or "layout"


def from_issue(body: str, number: int) -> dict:
    """The layout of an issue. What is typed in the form wins over what DeckHost filled in."""
    answers = fields(body)
    layout = unpack(answers.get("Layout") or body)
    for key, label in (("name", "Name"), ("author", "Made by"), ("description", "What it is for")):
        if label in answers:
            layout[key] = " ".join(answers[label].split()) if key != "description" else answers[label]
    layout["id"] = f"{slug(str(layout.get('name', '')))}-{number}"
    return layout


# ---------------------------------------------------------------- checking


def strings(value, where=""):
    """Every text in a layout, with the names it is under."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield f"{where}.{key}".lstrip("."), str(key)
            yield from strings(child, f"{where}.{key}".lstrip("."))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from strings(child, f"{where}[{index}]")
    elif isinstance(value, str):
        yield where, value


def private_in(text: str) -> str | None:
    without_programs = PROGRAMS.sub("", text)
    return next((what for what, pattern in PRIVATE.items() if pattern.search(without_programs)), None)


def is_plain_svg(svg) -> bool:
    """Whether an icon only draws: nothing that loads something or runs."""
    if not isinstance(svg, str) or len(svg) > LARGEST_ICON or "<!" in svg or "<?" in svg:
        return False
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return False

    def is_plain(element) -> bool:
        if element.tag.rsplit("}", 1)[-1].lower() not in SHAPES:
            return False
        for name, value in element.attrib.items():
            name = name.rsplit("}", 1)[-1].lower()
            if name.startswith("on") or (name == "href" and not value.startswith("#")) or "url(" in value.lower().replace("url(#", ""):
                return False
        return True

    return root.tag.rsplit("}", 1)[-1] == "svg" and all(is_plain(element) for element in root.iter())


def bindings(layout: dict):
    """Every control: its page's name, its id and what is on it."""
    for page in layout["layouts"]:
        for binding in page["bindings"]:
            yield page["name"], binding["controlId"], binding


def actions(layout: dict):
    """Every action, wherever it is: where, the reference and its settings."""
    for page, control, binding in bindings(layout):
        where = f"{page}, {control}"
        yield where, binding["action"]
        for step in binding.get("steps") or []:
            yield where, step["action"]
        for node in (binding.get("workflow") or {}).get("nodes") or []:
            if node.get("action"):
                yield where, node["action"]
    for workflow in layout.get("sharedWorkflows") or []:
        for node in workflow.get("nodes") or []:
            if node.get("action"):
                yield "a shared workflow", node["action"]


def problems(layout, stem: str) -> list[str]:
    try:
        return structure_problems(layout, stem) or content_problems(layout)
    except (KeyError, TypeError, AttributeError, RecursionError):
        return ["it isn't built the way DeckHost makes a layout"]


def structure_problems(layout, stem: str) -> list[str]:
    if not isinstance(layout, dict) or layout.get("format") != FORMAT:
        return ["it isn't a DeckHost layout"]
    found = [f"unknown field '{key}'" for key in layout if key not in KNOWN]
    if layout.get("version") != VERSION:
        found.append(f"'version' must be {VERSION}")
    if not ID.match(str(layout.get("id", ""))) or layout["id"] != stem:
        found.append("'id' must be the file's name: lowercase letters, digits and '-'")
    if not str(layout.get("name") or "").strip():
        found.append("it has no name")
    for key, longest in LENGTHS.items():
        text = layout.get(key) or ""
        if not isinstance(text, str) or len(text) > longest:
            found.append(f"'{key}' can be at most {longest} characters")
    if layout.get("madeOn") not in SYSTEMS | {None}:
        found.append(f"'madeOn' must be one of {', '.join(sorted(SYSTEMS))}")
    pages = layout.get("layouts")
    if not isinstance(pages, list) or not 0 < len(pages) <= MOST_LAYOUTS:
        return [*found, f"it must have 1 to {MOST_LAYOUTS} pages and folders"]
    if pages[0].get("kind") or any(page.get("kind") not in ("page", "folder") for page in pages[1:]):
        found.append("the first page must be the profile, and the others pages or folders")
    if len(json.dumps(layout, ensure_ascii=False).encode()) > LARGEST:
        found.append("it is too large")
    if not any(True for _ in bindings(layout)):
        found.append("there is nothing on its keys")
    for _, action in actions(layout):
        if not all(isinstance(action[key], str) and action[key] for key in ("pluginId", "actionId")):
            found.append("an action has no plugin")
        if not all(isinstance(value, str) for value in (action.get("settings") or {}).values()):
            found.append("a setting isn't a text")
    return found


def content_problems(layout: dict) -> list[str]:
    found = []
    icons = layout.get("icons") or {}
    for path, svg in icons.items():
        if not ICON.match(path) or not is_plain_svg(svg):
            found.append(f"the icon '{path}' isn't a plain drawing")
    for page, control, binding in bindings(layout):
        icon = (binding.get("appearance") or {}).get("iconPath")
        if icon and icon not in icons:
            found.append(f"{page}, {control}: its icon isn't in the layout")
    for where, text in strings({key: value for key, value in layout.items() if key != "icons"}):
        if where.lower().endswith("imagepath") and text.lower() != "imagepath":
            found.append(f"{where}: pictures can't be shared")
        elif not where.endswith(NOT_TEXTS) and (what := private_in(text)):
            found.append(f"{where}: this looks like {what}")
    for where, action in actions(layout):
        if action["actionId"] == "system.type-text" and (action.get("settings") or {}).get("text"):
            found.append(f"{where}: texts to type can't be shared")
    return found


def check(paths: list[pathlib.Path]) -> int:
    failed = 0
    for path in paths:
        try:
            issues = problems(load(path), path.stem)
        except (ValueError, RecursionError) as error:
            issues = [f"not valid JSON: {error}"]
        print(f"{'FAIL' if issues else 'ok  '} {path.name}")
        for issue in issues:
            print(f"     - {issue}")
        failed += bool(issues)
    return 1 if failed else 0


# ---------------------------------------------------------------- for the reviewer


def code(text) -> str:
    """Somebody else's text as code, so nothing in it is a link, a mention or a heading."""
    text = " ".join(str(text).split())
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{ticks} {text} {ticks}" if text else "(empty)"


def summary(layout: dict) -> str:
    every = list(actions(layout))
    plugins = sorted({(action["pluginId"], action.get("pluginName") or "") for _, action in every if action["pluginId"] not in OWN_PLUGINS})
    lines = [
        f"- Name: {code(layout['name'])}",
        f"- Made by: {code(layout.get('author') or '')}",
        f"- What it is for: {code(layout.get('description') or '')}",
        f"- Made on: {code(layout.get('device') or '')}, {layout.get('madeOn') or 'unknown'}",
        f"- Pages and folders: {len(layout['layouts'])}, controls in use: {sum(1 for _ in bindings(layout))}",
        "",
        "**Plugins it uses**",
        "",
        *([f"- {code(name or plugin)} ({code(plugin)})" for plugin, name in plugins] or ["None, everything comes with DeckHost."]),
        "",
        "**What its keys start, open, send or type** (read every line)",
        "",
    ]
    outside = [(where, action) for where, action in every if f"{action['pluginId']}:{action['actionId']}".lower() in OUTSIDE]
    for where, action in outside:
        lines.append(f"- {code(where)}: {code(action.get('actionName') or action['actionId'])}")
        lines += [f"  - {code(key)}: {code(value)}" for key, value in (action.get("settings") or {}).items()]
    if not outside:
        lines.append("Nothing.")
    others = [(where, action) for where, action in every if (where, action) not in outside and action.get("settings")]
    lines += ["", f"<details><summary>All other settings ({len(others)})</summary>", ""]
    for where, action in others:
        settings = ", ".join(f"{code(key)} = {code(value)}" for key, value in action["settings"].items())
        lines.append(f"- {code(where)}: {code(action.get('actionName') or action['actionId'])}: {settings}")
    return "\n".join([*lines, "", "</details>"])


# ---------------------------------------------------------------- commands


def write(layout: dict) -> pathlib.Path:
    LAYOUTS.mkdir(exist_ok=True)
    path = LAYOUTS / f"{layout['id']}.json"
    path.write_text(json.dumps(layout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def build(output: pathlib.Path) -> int:
    paths = sorted(LAYOUTS.glob("*.json"))
    if check(paths):
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"version": 1, "layouts": [load(path) for path in paths]}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{output}: {len(paths)} layouts")
    return 0


def main(arguments: list[str]) -> int:
    match arguments:
        case ["check", *files]:
            return check([pathlib.Path(file) for file in files] or sorted(LAYOUTS.glob("*.json")))
        case ["summary", file]:
            print(summary(load(pathlib.Path(file))))
            return 0
        case ["build", output]:
            return build(pathlib.Path(output))
        case ["from-issue", number] if number.isdigit():
            try:
                layout = from_issue(os.environ.get("ISSUE_BODY", ""), int(number))
                if issues := problems(layout, layout["id"]):
                    raise LayoutError("It can't be added like this:\n" + "\n".join(f"- {code(issue)}" for issue in issues[:20]))
            except LayoutError as error:
                print(error)
                return 1
            print(write(layout).relative_to(ROOT))
            return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
