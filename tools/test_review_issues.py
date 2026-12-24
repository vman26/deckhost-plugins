"""Tests for tools/review_issues.py, in the style of tools/test_mirror.py."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import review_issues  # noqa: E402

PLUGIN_ID = "com.example.dial"
REPOSITORY = "https://github.com/example/dial"


def item(version="2.0"):
    return {"id": PLUGIN_ID, "version": version, "repository": REPOSITORY, "reasons": ["it asks for new permissions: network"]}


def issue(number, version="2.0"):
    return {"number": number, "title": review_issues.title_of(item(version)), "body": review_issues.body_of(item(version))}


class WaitingTests(unittest.TestCase):
    def test_waiting_package_that_failed_the_checks_is_included(self):
        # Arrange
        report = {"updated": [{"id": PLUGIN_ID, "version": "2.0"}], "review": []}

        # Act
        items = review_issues.waiting(report, [f"overrides/updates/{PLUGIN_ID}.json"], lambda _: REPOSITORY)

        # Assert
        self.assertEqual(items, [{"id": PLUGIN_ID, "version": "2.0", "repository": REPOSITORY, "reasons": [review_issues.FAILED_CHECKS]}])


class PlanTests(unittest.TestCase):
    def test_plan_no_open_issue_creates_one(self):
        # Act
        steps = review_issues.plan([item()], [], set())

        # Assert
        self.assertEqual(steps, [("create", item())])

    def test_plan_same_release_changes_nothing(self):
        # Act
        steps = review_issues.plan([item()], [issue(1)], set())

        # Assert
        self.assertEqual(steps, [])

    def test_plan_newer_release_rewrites_the_open_issue(self):
        # Act
        steps = review_issues.plan([item("3.0")], [issue(1)], set())

        # Assert
        self.assertEqual(steps, [("edit", 1, item("3.0"))])

    def test_plan_several_issues_of_one_plugin_keeps_the_newest(self):
        # Act
        steps = review_issues.plan([item()], [issue(1, "1.0"), issue(2)], set())

        # Assert
        self.assertEqual([step[:2] for step in steps], [("close", 1)])

    def test_plan_plugin_without_a_review_closes_its_issue(self):
        # Act
        steps = review_issues.plan([], [issue(1)], set())

        # Assert
        self.assertEqual([step[:2] for step in steps], [("close", 1)])

    def test_plan_plugin_that_could_not_be_read_keeps_its_issue(self):
        # Act
        steps = review_issues.plan([], [issue(1)], {PLUGIN_ID})

        # Assert
        self.assertEqual(steps, [])

    def test_plan_issue_with_another_title_is_left_alone(self):
        # Act
        steps = review_issues.plan([], [{"number": 1, "title": "Something else", "body": ""}], set())

        # Assert
        self.assertEqual(steps, [])


if __name__ == "__main__":
    unittest.main()
