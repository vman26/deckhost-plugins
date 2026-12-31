#!/usr/bin/env python3
"""Shared USB devices: button boxes, pedals and pads people taught DeckHost in its device creator.

    python3 tools/devices.py check [files…]        # the devices (all when none are given)
    python3 tools/devices.py summary <file>         # what a device is, as Markdown for the reviewer
    python3 tools/devices.py from-issue <number>    # write devices/<maker>-<model>.json from an issue's text, which is in
                                                    # the ISSUE_BODY environment variable; prints the file
    python3 tools/devices.py build <output.json>    # every device in the one file DeckHost reads

One file per real device: its name comes from the maker and the model, so sharing a device that is listed already changes it.
A device is only data (USB ids, keys and knobs, and where they are in what the device sends); nothing in it runs.
"""

import json
import math
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))  # not there with python3 -I
from layouts import LayoutError, code, fields, load, private_in, unpack  # noqa: E402

DEVICES = ROOT / "devices"
FORMAT = "deckhost-usb-device"
VERSION = 1
CODE = re.compile(r"DHD1:([A-Za-z0-9_\-\s]+)")
ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LONGEST_ID = 80
MOST_CONTROLS = 256
LARGEST_REPORT = 4096
LARGEST_LAYOUT = 10_000
KINDS = {"key": ("key", {"bit", "value"}), "knob": ("encoder", {"relative", "absolute"})}
KNOWN = {"format", "version", "id", "maker", "model", "author", "notes", "usbName", "vendorId", "productId", "usagePage", "usage", "controls"}
CONTROL_KNOWN = {"id", "name", "kind", "x", "y", "width", "height", "input", "press"}
INPUT_KNOWN = {"kind", "byte", "mask", "value", "reportId", "invert"}
LENGTHS = {"maker": 40, "model": 60, "author": 60, "notes": 500, "usbName": 120}
# DeckHost drives these itself (Elgato).
OWN_VENDORS = {0x0FD9}


# ---------------------------------------------------------------- reading an issue


def make_id(maker: str, model: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{maker} {model}".lower()).strip("-")[:LONGEST_ID].strip("-")


def from_issue(body: str) -> dict:
    """The device of an issue. What is typed in the form wins over what DeckHost filled in."""
    answers = fields(body)
    device = unpack(answers.get("Device") or body, CODE, "device")
    for key, label in (("maker", "Maker"), ("model", "Model"), ("author", "Taught by"), ("notes", "Good to know")):
        if label in answers:
            device[key] = answers[label].strip() if key == "notes" else " ".join(answers[label].split())
    device["id"] = make_id(str(device.get("maker") or ""), str(device.get("model") or ""))
    return device


# ---------------------------------------------------------------- checking


def is_number(value, lowest: int, highest: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and lowest <= value <= highest


def problems(device, stem: str) -> list[str]:
    if not isinstance(device, dict) or device.get("format") != FORMAT:
        return ["it isn't a DeckHost USB device"]
    found = [f"unknown field '{key}'" for key in device if key not in KNOWN]
    if device.get("version") != VERSION:
        found.append(f"'version' must be {VERSION}")
    for key, longest in LENGTHS.items():
        text = device.get(key) or ""
        if not isinstance(text, str) or len(text) > longest:
            found.append(f"'{key}' can be at most {longest} characters")
        elif what := private_in(text):
            found.append(f"'{key}': this looks like {what}")
    for key in ("maker", "model"):
        if not str(device.get(key) or "").strip():
            found.append(f"it has no {key}")
    own_id = str(device.get("id") or "")
    if not ID.match(own_id) or len(own_id) > LONGEST_ID or own_id != stem or own_id != make_id(str(device.get("maker")), str(device.get("model"))):
        found.append("'id' and the file's name must be the maker and the model: lowercase letters, digits and '-'")
    for key in ("vendorId", "productId"):
        if not is_number(device.get(key), 0, 0xFFFF):
            found.append(f"'{key}' must be a USB id, 0 to 65535")
    if device.get("vendorId") == 0 or device.get("vendorId") in OWN_VENDORS:
        found.append("DeckHost drives this device by itself, or it has no USB ids")
    for key in ("usagePage", "usage"):
        if device.get(key) is not None and not is_number(device[key], 0, 0xFFFF):
            found.append(f"'{key}' must be 0 to 65535")
    return found + control_problems(device.get("controls"))


def control_problems(controls) -> list[str]:
    if not isinstance(controls, list) or not 0 < len(controls) <= MOST_CONTROLS:
        return [f"it must have 1 to {MOST_CONTROLS} keys and knobs"]
    found = []
    ids: list[str] = []
    inputs: list[str] = []
    for number, control in enumerate(controls, 1):
        if not isinstance(control, dict) or control.get("kind") not in KINDS or not isinstance(control.get("id"), str) or not isinstance(control.get("name"), str):
            found.append(f"control {number} isn't a key or knob")
            continue
        where, (prefix, kinds) = control["id"], KINDS[control["kind"]]
        found += [f"{where}: unknown field '{key}'" for key in control if key not in CONTROL_KNOWN]
        if not re.fullmatch(rf"{prefix}\.(0|[1-9]\d{{0,2}})", where):
            found.append(f"control {number}: its id must be {prefix}.0, {prefix}.1, …")
        if not control["name"].strip() or len(control["name"]) > 40:
            found.append(f"{where}: its name must have 1 to 40 characters")
        elif what := private_in(control["name"]):
            found.append(f"{where}: its name looks like {what}")
        if any(isinstance(control.get(key), bool) or not isinstance(control.get(key), (int, float)) or not math.isfinite(control[key])
               or not (0 <= control[key] if key in "xy" else 0 < control[key]) or control[key] > LARGEST_LAYOUT for key in ("x", "y", "width", "height")):
            found.append(f"{where}: its place or size isn't right")
        parts = [("input", kinds)] + ([("press", KINDS["key"][1])] if control.get("press") is not None else [])
        if control["kind"] == "key" and control.get("press") is not None:
            found.append(f"{where}: only a knob has a push of its own")
        for part, allowed in parts:
            found += [f"{where}, {part}: {problem}" for problem in input_problems(control.get(part), allowed)]
            inputs.append(json.dumps(control.get(part), sort_keys=True))
        ids.append(where)
    if len(set(ids)) != len(ids):
        found.append("two controls have the same id")
    if len(set(inputs)) != len(inputs):
        found.append("two controls are the same place in what the device sends")
    return found


def input_problems(value, allowed: set[str]) -> list[str]:
    if not isinstance(value, dict) or value.get("kind") not in allowed:
        return [f"it must be one of {', '.join(sorted(allowed))}"]
    found = [f"unknown field '{key}'" for key in value if key not in INPUT_KNOWN]
    if not is_number(value.get("byte"), 0, LARGEST_REPORT):
        found.append(f"'byte' must be 0 to {LARGEST_REPORT}")
    if any(not is_number(value.get(key, 0), 0, 0xFF) for key in ("mask", "value")):
        found.append("'mask' and 'value' must be 0 to 255")
    if value["kind"] == "bit" and not value.get("mask"):
        found.append("a bit needs a 'mask'")
    if value.get("reportId") is not None and not is_number(value["reportId"], 0, 0xFF):
        found.append("'reportId' must be 0 to 255")
    if not isinstance(value.get("invert", False), bool):
        found.append("'invert' must be true or false")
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


def usb(device: dict) -> str:
    return f"{device['vendorId']:04X}:{device['productId']:04X}"


def describe(value: dict) -> str:
    where = f"byte {value['byte']}" + (f" of report {value['reportId']}" if value.get("reportId") is not None else "")
    what = {"bit": f"bit 0x{value.get('mask', 0):02X}", "value": f"= {value.get('value', 0)}", "relative": "steps", "absolute": "position"}[value["kind"]]
    return f"{where}, {what}" + (", inverted" if value.get("invert") else "")


def counts(device: dict) -> str:
    knobs = sum(control["kind"] == "knob" for control in device["controls"])
    return f"{len(device['controls']) - knobs} keys, {knobs} knobs"


def summary(device: dict, listed: dict | None, others: list[dict]) -> str:
    """What the reviewer needs. <listed> is the same device as it is in the list now, <others> the rest of the list."""
    lines = [
        f"- Maker: {code(device['maker'])}",
        f"- Model: {code(device['model'])}",
        f"- Taught by: {code(device.get('author') or '')}",
        f"- Good to know: {code(device.get('notes') or '')}",
        f"- USB ids: `{usb(device)}`, and it calls itself {code(device.get('usbName') or '')}",
        f"- Controls: {counts(device)}",
        "",
    ]
    if listed is not None:
        lines += ["> [!IMPORTANT]", f"> **This device is in the list already.** Merging changes it for everyone. It had {counts(listed)} and USB ids `{usb(listed)}`; "
                  "the changed lines are under *Files changed*.", ""]
    if same := [other for other in others if other["id"] != device["id"] and usb(other) == usb(device)]:
        lines += ["> [!WARNING]", "> **Other devices in the list have the same USB ids.** Is this one of them under another name? Then improve that one instead.", ">",
                  *(f"> - {code(other['maker'] + ' ' + other['model'])}, {counts(other)}" for other in same), ""]
    lines += ["| Control | Name | Where it is in what the device sends |", "|---|---|---|"]
    for control in device["controls"]:
        push = f"; push: {describe(control['press'])}" if control.get("press") else ""
        lines.append(f"| {control['id']} | {code(control['name']).replace('|', '/')} | {describe(control['input'])}{push} |")
    return "\n".join(lines)


# ---------------------------------------------------------------- commands


def every() -> list[dict]:
    return [load(path) for path in sorted(DEVICES.glob("*.json"))]


def as_text(device: dict) -> str:
    return json.dumps(device, ensure_ascii=False, indent=2) + "\n"


def write(device: dict) -> pathlib.Path:
    DEVICES.mkdir(exist_ok=True)
    path = DEVICES / f"{device['id']}.json"
    if path.exists() and load(path) == device:
        raise LayoutError("This device is in the list already, exactly like this.")
    path.write_text(as_text(device), encoding="utf-8")
    return path


def listed_before(name: str) -> dict | None:
    """The device as it is on the branch the pull request is made from (the working copy has the new one)."""
    shown = subprocess.run(["git", "show", f"HEAD:devices/{name}"], cwd=ROOT, capture_output=True, check=False)
    return json.loads(shown.stdout) if shown.returncode == 0 else None


def build(output: pathlib.Path) -> int:
    if check(sorted(DEVICES.glob("*.json"))):
        return 1
    devices = every()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"version": 1, "devices": devices}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{output}: {len(devices)} devices")
    return 0


def main(arguments: list[str]) -> int:
    match arguments:
        case ["check", *files]:
            return check([pathlib.Path(file) for file in files] or sorted(DEVICES.glob("*.json")))
        case ["summary", file]:
            print(summary(load(pathlib.Path(file)), listed_before(pathlib.Path(file).name), every()))
            return 0
        case ["build", output]:
            return build(pathlib.Path(output))
        case ["from-issue", number] if number.isdigit():
            try:
                device = from_issue(os.environ.get("ISSUE_BODY", ""))
                if issues := problems(device, device["id"]):
                    raise LayoutError("It can't be added like this:\n" + "\n".join(f"- {code(issue)}" for issue in issues[:20]))
                path = write(device)
            except LayoutError as error:
                print(error)
                return 1
            print(path.relative_to(ROOT))
            return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
