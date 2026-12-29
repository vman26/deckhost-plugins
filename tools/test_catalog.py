"""Tests for tools/catalog.py: the discovery search, reading packages and the updates.

In the style of tools/test_mirror.py: names are test_<function>_<scenario>_<expected>, Arrange / Act /
Assert with one Act, no loops or conditions in a test body, named constants.
"""

import io
import json
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import catalog  # noqa: E402

QUERY = "topic:streamdeck-plugin archived:false"
PLUGIN_ID = "com.viddie.dice"


def repositories(count, start=0):
    return [{"html_url": f"https://github.com/o/r{index}"} for index in range(start, start + count)]


class FakeSearch:
    """Answers search/repositories calls with the given pages (page number → items)."""

    def __init__(self, pages):
        self.pages = pages
        self.asked = []

    def __call__(self, path):
        page = int(path.rsplit("&page=", 1)[1])
        self.asked.append(page)
        return {"items": self.pages.get(page, [])}


def search(pages):
    fake = FakeSearch(pages)
    with mock.patch.object(catalog, "github", fake):
        found = list(catalog.search_repositories(QUERY))
    return found, fake.asked


class SearchRepositoriesTests(unittest.TestCase):
    def test_search_repositories_full_first_page_reads_the_second(self):
        # Arrange
        pages = {1: repositories(catalog.SEARCH_PAGE_SIZE), 2: repositories(3, start=catalog.SEARCH_PAGE_SIZE)}

        # Act
        found, asked = search(pages)

        # Assert
        self.assertEqual(len(found), catalog.SEARCH_PAGE_SIZE + 3)
        self.assertEqual(asked, [1, 2])

    def test_search_repositories_short_page_is_the_last_one_read(self):
        # Arrange
        pages = {1: repositories(5)}

        # Act
        found, asked = search(pages)

        # Assert
        self.assertEqual(len(found), 5)
        self.assertEqual(asked, [1])

    def test_search_repositories_stops_at_githubs_result_limit(self):
        # Arrange
        pages = {page: repositories(catalog.SEARCH_PAGE_SIZE) for page in range(1, catalog.SEARCH_MAX_PAGES + 3)}

        # Act
        _, asked = search(pages)

        # Assert
        self.assertEqual(asked, list(range(1, catalog.SEARCH_MAX_PAGES + 1)))


class ReadManifestTests(unittest.TestCase):
    def test_read_manifest_package_zipped_with_windows_paths_is_read(self):
        # Arrange
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(f"{PLUGIN_ID}.sdPlugin\\manifest.json", json.dumps({"Name": "Dice", "Version": "1.0.4", "Author": "A"}))

        # Act
        manifest = catalog.read_manifest(buffer.getvalue())

        # Assert
        self.assertEqual((manifest["id"], manifest["version"]), (PLUGIN_ID, "1.0.4"))


class UpdateTests(unittest.TestCase):
    """update() with one listed plugin (version 1.0) in a temporary catalog."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.overrides = self.root / "overrides"
        self.overrides.mkdir()
        (self.root / "plugins").mkdir()
        self.listed = self.entry("1.0", "v1", "a" * 64)
        (self.root / "plugins" / f"{PLUGIN_ID}.json").write_text(json.dumps(self.listed), encoding="utf-8")

    @staticmethod
    def entry(version, tag, sha256):
        return {
            "id": PLUGIN_ID, "name": "Dice", "author": "o", "description": "Dice.", "version": version,
            "repository": "https://github.com/o/r", "download_url": f"https://github.com/o/r/releases/download/{tag}/dice.zip",
            "sha256": sha256,
        }

    def update(self, release, approved=(), downloadable=True):
        with (mock.patch.object(catalog, "ROOT", self.root), mock.patch.object(catalog, "PLUGINS", self.root / "plugins"),
              mock.patch.object(catalog, "entry_from_release", side_effect=[release]),
              mock.patch.object(catalog, "is_downloadable", return_value=downloadable)):
            catalog.update([], set(approved), self.overrides)
        return json.loads((self.root / "update-report.json").read_text(encoding="utf-8"))

    def test_update_higher_version_is_taken(self):
        # Act
        report = self.update(self.entry("1.1", "v2", "b" * 64))

        # Assert
        self.assertEqual([item["version"] for item in report["updated"]], ["1.1"])

    def test_update_new_release_with_the_same_version_needs_no_review(self):
        # Act
        report = self.update(self.entry("1.0", "v2", "b" * 64))

        # Assert
        self.assertEqual(report, {"updated": [], "review": [], "unread": []})

    def test_update_same_version_and_the_listed_package_is_gone_needs_a_review(self):
        # Act
        report = self.update(self.entry("1.0", "v2", "b" * 64), downloadable=False)

        # Assert
        self.assertEqual([item["id"] for item in report["review"]], [PLUGIN_ID])

    def test_update_listed_file_replaced_in_its_release_needs_a_review(self):
        # Act
        report = self.update(self.entry("1.0", "v1", "b" * 64))

        # Assert
        self.assertEqual([item["id"] for item in report["review"]], [PLUGIN_ID])

    def test_update_release_that_cannot_be_read_is_reported_as_unread(self):
        # Act
        report = self.update(ValueError("no release"))

        # Assert
        self.assertEqual(report["unread"], [PLUGIN_ID])

    def test_update_approved_same_version_is_listed(self):
        # Arrange
        release = self.entry("1.0", "v2", "b" * 64)

        # Act
        self.update(release, approved=[PLUGIN_ID])

        # Assert
        self.assertEqual(catalog.with_override(self.listed, self.overrides)["sha256"], release["sha256"])

    def test_with_override_approved_over_another_package_is_ignored(self):
        # Arrange
        self.update(self.entry("1.0", "v2", "b" * 64), approved=[PLUGIN_ID])
        changed = self.listed | {"sha256": "c" * 64}

        # Act
        entry = catalog.with_override(changed, self.overrides)

        # Assert
        self.assertEqual(entry, changed)


class DiscoverTests(unittest.TestCase):
    def test_discover_skipped_id_is_not_written(self):
        # Arrange
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        plugins = pathlib.Path(folder.name)
        found = UpdateTests.entry("1.0", "v1", "a" * 64)

        # Act
        with (mock.patch.object(catalog, "PLUGINS", plugins), mock.patch.object(catalog, "load", return_value=[]),
              mock.patch.object(catalog, "entry_from_release", return_value=found),
              mock.patch.object(catalog, "search_repositories", return_value=repositories(1))):
            catalog.discover(["topic"], {PLUGIN_ID})

        # Assert
        self.assertEqual(list(plugins.iterdir()), [])

    def test_discover_ignored_repository_is_not_looked_up(self):
        # Arrange
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        plugins = pathlib.Path(folder.name)
        ignored = [{"id": PLUGIN_ID, "repository": repositories(1)[0]["html_url"].upper()}]

        # Act
        with (mock.patch.object(catalog, "PLUGINS", plugins), mock.patch.object(catalog, "load", return_value=ignored),
              mock.patch.object(catalog, "entry_from_release") as looked_up,
              mock.patch.object(catalog, "search_repositories", return_value=repositories(1))):
            catalog.discover(["topic"])

        # Assert
        looked_up.assert_not_called()

    def test_ignored_every_plugin_has_an_id_a_repository_and_a_reason(self):
        # Act
        incomplete = [plugin for plugin in catalog.load(catalog.IGNORED) if not (plugin.get("id") and plugin.get("repository") and plugin.get("reason"))]

        # Assert
        self.assertEqual(incomplete, [])


class RenewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / f"{PLUGIN_ID}.json"
        self.waiting = UpdateTests.entry("1.0", "v1", "a" * 64)
        self.path.write_text(json.dumps(self.waiting), encoding="utf-8")

    def renew(self, release, downloadable=False):
        with (mock.patch.object(catalog, "is_downloadable", return_value=downloadable),
              mock.patch.object(catalog, "entry_from_release", side_effect=[release])):
            catalog.renew([self.path])

    def test_renew_download_still_there_changes_nothing(self):
        # Act
        self.renew(UpdateTests.entry("2.0", "v2", "b" * 64), downloadable=True)

        # Assert
        self.assertEqual(catalog.load(self.path), self.waiting)

    def test_renew_download_gone_takes_the_newest_release(self):
        # Arrange
        newest = UpdateTests.entry("2.0", "v2", "b" * 64)

        # Act
        self.renew(newest)

        # Assert
        self.assertEqual(catalog.load(self.path), newest)

    def test_renew_no_release_left_removes_the_entry(self):
        # Act
        self.renew(ValueError("no release"))

        # Assert
        self.assertFalse(self.path.exists())

    def test_renew_network_problem_keeps_the_entry(self):
        # Act
        self.renew(OSError("timed out"))

        # Assert
        self.assertEqual(catalog.load(self.path), self.waiting)


if __name__ == "__main__":
    unittest.main()
