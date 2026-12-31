"""Tests for tools/devices.py: reading a shared USB device from an issue, and checking it.

Names are test_<function>_<scenario>_<expected>, Arrange / Act / Assert with one Act, no loops or conditions
in a test body, named constants.
"""

import base64
import json
import pathlib
import sys
import tempfile
import unittest
import zlib
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import devices  # noqa: E402

ID = "acme-foot-pedal-fp3"

# A code DeckHost itself made (ShareDeviceViewModel).
FROM_DECKHOST = (pathlib.Path(__file__).resolve().parent / "fixtures" / "shared-device.txt").read_text(encoding="utf-8")


def key(number, **changes):
    return {"id": f"key.{number}", "name": f"Key {number + 1}", "kind": "key", "x": 86 * number, "y": 0, "width": 72, "height": 72,
            "input": {"kind": "bit", "byte": 1, "mask": 1 << number, "value": 0, "invert": False}} | changes


def device(**changes):
    return {
        "format": "deckhost-usb-device", "version": 1, "id": ID, "maker": "Acme", "model": "Foot Pedal FP3",
        "vendorId": 0x16C0, "productId": 0x05DF, "usagePage": 0xFF00, "usage": 1,
        "controls": [key(0), key(1), {
            "id": "encoder.0", "name": "Knob 1", "kind": "knob", "x": 8, "y": 94, "width": 56, "height": 56,
            "input": {"kind": "relative", "byte": 2}, "press": {"kind": "bit", "byte": 1, "mask": 16},
        }],
    } | changes


def issue(code, maker="Acme", model="Foot Pedal FP3"):
    return f"### Maker\n\n{maker}\n\n### Model\n\n{model}\n\n### Good to know\n\n_No response_\n\n### Taught by\n\nRobin\n\n### Device\n\n{code}\n\n### Before you share it\n\n- [X] yes"


def pack(value):
    return "DHD1:" + base64.urlsafe_b64encode(zlib.compress(json.dumps(value).encode())).decode().rstrip("=")


class FromIssueTests(unittest.TestCase):
    def test_from_issue_made_by_deckhost_has_no_problems(self):
        # Act
        read = devices.from_issue(issue(FROM_DECKHOST))

        # Assert
        self.assertEqual(devices.problems(read, ID), [])

    def test_from_issue_other_model_typed_gives_another_id(self):
        # Act
        read = devices.from_issue(issue(pack(device()), model="Foot  Pedal FP4"))

        # Assert
        self.assertEqual((read["id"], read["model"], read["author"]), ("acme-foot-pedal-fp4", "Foot Pedal FP4", "Robin"))

    def test_from_issue_without_a_code_says_what_to_do(self):
        # Act, Assert
        with self.assertRaisesRegex(devices.LayoutError, "no device in it.*field Device"):
            devices.from_issue(issue("hello"))


class ProblemsTests(unittest.TestCase):
    def assert_problem(self, expected, **changes):
        self.assertIn(expected, "\n".join(devices.problems(device(**changes), ID)))

    def test_problems_good_device_has_none(self):
        self.assertEqual(devices.problems(device(), ID), [])

    def test_problems_own_name_as_id_is_found(self):
        self.assertIn("must be the maker and the model", devices.problems(device(id="my-pedal"), "my-pedal")[0])

    def test_problems_path_as_id_is_found(self):
        self.assertIn("must be the maker and the model", devices.problems(device(id="../x"), "../x")[0])

    def test_problems_stream_deck_is_found(self):
        self.assert_problem("drives this device by itself", vendorId=0x0FD9)

    def test_problems_email_address_in_a_name_is_found(self):
        self.assert_problem("an e-mail address", controls=[key(0, name="me@example.org")])

    def test_problems_same_input_twice_is_found(self):
        self.assert_problem("the same place", controls=[key(0), key(1, input=key(0)["input"])])

    def test_problems_same_id_twice_is_found(self):
        self.assert_problem("the same id", controls=[key(0), key(1, id="key.0")])

    def test_problems_key_that_turns_is_found(self):
        self.assert_problem("must be one of bit, value", controls=[key(0, input={"kind": "relative", "byte": 1})])

    def test_problems_place_that_is_no_number_is_found(self):
        self.assert_problem("place or size", controls=[key(0, x=float("nan"))])

    def test_problems_no_controls_is_found(self):
        self.assert_problem("1 to 256 keys and knobs", controls=[])

    def test_problems_unknown_field_is_found(self):
        self.assert_problem("unknown field 'command'", command="x")


class SummaryTests(unittest.TestCase):
    def test_summary_listed_already_says_so(self):
        self.assertIn("in the list already", devices.summary(device(), device(controls=[key(0)]), [device()]))

    def test_summary_same_usb_ids_warns(self):
        # Arrange
        other = device(id="noname-pad", maker="Noname", model="Pad")

        # Act
        text = devices.summary(device(), None, [device(), other])

        # Assert
        self.assertIn("have the same USB ids", text)

    def test_summary_new_device_has_no_warnings(self):
        self.assertNotIn("[!", devices.summary(device(), None, [device()]))


class WriteTests(unittest.TestCase):
    def test_write_same_device_again_is_refused(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(devices, "DEVICES", pathlib.Path(folder)):
            # Arrange
            devices.write(device())

            # Act, Assert
            with self.assertRaisesRegex(devices.LayoutError, "exactly like this"):
                devices.write(device())

    def test_build_devices_are_in_one_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(devices, "DEVICES", pathlib.Path(folder)):
            # Arrange
            devices.write(device())
            output = pathlib.Path(folder) / "site" / "devices.json"

            # Act
            code = devices.build(output)

            # Assert
            self.assertEqual((code, [entry["id"] for entry in json.loads(output.read_text())["devices"]]), (0, [ID]))


if __name__ == "__main__":
    unittest.main()
