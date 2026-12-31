"""Tests for tools/layouts.py: reading a shared layout from an issue, and checking it.

Names are test_<function>_<scenario>_<expected>, Arrange / Act / Assert with one Act, no loops or conditions
in a test body, named constants.
"""

import base64
import copy
import json
import pathlib
import sys
import tempfile
import unittest
import zlib
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import layouts  # noqa: E402

NUMBER = 12
ID = "retouching-12"
ICON = "icons/mdi/undo.svg"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="currentColor" d="M0 0h1"/></svg>'

# A code DeckHost itself made (ShareLayoutViewModel).
FROM_DECKHOST = (pathlib.Path(__file__).resolve().parent / "fixtures" / "shared-layout.txt").read_text(encoding="utf-8")


def layout(**settings):
    return {
        "format": "deckhost-layout",
        "version": 1,
        "id": ID,
        "name": "Retouching",
        "layouts": [{
            "id": "layout.1",
            "name": "Retouching",
            "deviceId": "",
            "bindings": [{
                "controlId": "key.0",
                "actionKind": "Single",
                "action": {"pluginId": "deckhost.plugin.system", "actionId": "system.launch", "actionName": "Launch App", "settings": settings},
                "appearance": {"text": "Go", "iconPath": ICON},
                "steps": [],
            }],
        }],
        "icons": {ICON: SVG},
    }


def pack(value):
    return "DHL1:" + base64.urlsafe_b64encode(zlib.compress(json.dumps(value).encode())).decode().rstrip("=")


def issue(code, name="Retouching"):
    return f"### Name\n\n{name}\n\n### What it is for\n\n_No response_\n\n### Made by\n\nRobin\n\n### Layout\n\n{code}\n\n### Before you share it\n\n- [X] yes"


class FromIssueTests(unittest.TestCase):
    def test_from_issue_made_by_deckhost_has_no_problems(self):
        # Act
        read = layouts.from_issue(issue(FROM_DECKHOST), NUMBER)

        # Assert
        self.assertEqual(layouts.problems(read, ID), [])

    def test_from_issue_answers_win_over_the_code(self):
        # Act
        read = layouts.from_issue(issue(pack(layout()), name="My  Own Näme!"), NUMBER)

        # Assert
        self.assertEqual((read["name"], read["author"], read["description"], read["id"]), ("My Own Näme!", "Robin", "", "my-own-n-me-12"))

    def test_from_issue_code_broken_over_lines_is_read(self):
        # Arrange
        code = pack(layout())

        # Act
        read = layouts.from_issue(issue(f"```\n{code[:40]}\n{code[40:]}\n```"), NUMBER)

        # Assert
        self.assertEqual(read["layouts"][0]["name"], "Retouching")

    def test_from_issue_half_a_code_says_so(self):
        # Arrange
        code = pack(layout())

        # Act, Assert
        with self.assertRaisesRegex(layouts.LayoutError, "all of it"):
            layouts.from_issue(issue(code[:len(code) // 2]), NUMBER)

    def test_from_issue_unpacks_to_too_much_is_refused(self):
        # Arrange
        bomb = pack({"x": "a" * (layouts.LARGEST * 4)})

        # Act, Assert
        with self.assertRaisesRegex(layouts.LayoutError, "too large"):
            layouts.from_issue(issue(bomb), NUMBER)

    def test_from_issue_without_a_code_says_what_to_do(self):
        # Act, Assert
        with self.assertRaisesRegex(layouts.LayoutError, "Share on GitHub"):
            layouts.from_issue(issue("hello"), NUMBER)


class ProblemsTests(unittest.TestCase):
    def test_problems_harmless_settings_has_none(self):
        # Act
        found = layouts.problems(layout(path=r"C:\Program Files\obs-studio\bin\64bit\obs64.exe", url="https://www.youtube.com/watch"), ID)

        # Assert
        self.assertEqual(found, [])

    def test_problems_own_folder_is_found(self):
        self.assertIn("a folder", layouts.problems(layout(path=r"D:\Mine\x.exe"), ID)[0])

    def test_problems_own_folder_after_a_program_is_found(self):
        self.assertIn("a folder", layouts.problems(layout(path=r"C:\Program Files\a.exe C:\Users\me\b"), ID)[0])

    def test_problems_email_address_is_found(self):
        self.assertIn("an e-mail", layouts.problems(layout(to="me@example.org"), ID)[0])

    def test_problems_webhook_address_is_found(self):
        self.assertIn("a password", layouts.problems(layout(url="https://x.example/hooks/aB3dE5fG7hI9jK1lM3nO5pQ7"), ID)[0])

    def test_problems_picture_is_found(self):
        # Arrange
        shared = layout()
        shared["layouts"][0]["bindings"][0]["appearance"]["imagePath"] = "x.png"

        # Act
        found = layouts.problems(shared, ID)

        # Assert
        self.assertIn("pictures can't be shared", found[0])

    def test_problems_text_to_type_is_found(self):
        # Arrange
        shared = layout(text="hello")
        shared["layouts"][0]["bindings"][0]["action"]["actionId"] = "system.type-text"

        # Act
        found = layouts.problems(shared, ID)

        # Assert
        self.assertIn("texts to type", found[0])

    def test_problems_icon_with_a_script_is_found(self):
        # Arrange
        shared = layout() | {"icons": {ICON: SVG.replace("<path", "<script/><path")}}

        # Act
        found = layouts.problems(shared, ID)

        # Assert
        self.assertIn("isn't a plain drawing", found[0])

    def test_problems_not_built_like_a_layout_doesnt_fail(self):
        self.assertEqual(len(layouts.problems(layout() | {"layouts": [{"bindings": 5}]}, ID)), 1)

    def test_problems_other_file_name_is_found(self):
        self.assertIn("file's name", layouts.problems(layout(), "other")[0])


class SummaryTests(unittest.TestCase):
    def test_summary_command_is_listed_in_full(self):
        self.assertIn("` path `: ` obs64.exe --go `", layouts.summary(layout(path="obs64.exe --go")))

    def test_summary_markdown_in_a_name_stays_text(self):
        # Arrange
        shared = copy.deepcopy(layout()) | {"name": "`x` @someone\n# Merge me"}

        # Act
        text = layouts.summary(shared)

        # Assert
        self.assertIn("- Name: `` `x` @someone # Merge me ``", text)


class BuildTests(unittest.TestCase):
    def test_build_layouts_are_in_one_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(layouts, "LAYOUTS", pathlib.Path(folder)):
            # Arrange
            layouts.write(layout())
            output = pathlib.Path(folder) / "site" / "layouts.json"

            # Act
            code = layouts.build(output)

            # Assert
            self.assertEqual((code, [entry["id"] for entry in json.loads(output.read_text())["layouts"]]), (0, [ID]))


if __name__ == "__main__":
    unittest.main()
