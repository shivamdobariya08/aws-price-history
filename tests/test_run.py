"""The whole command, against a stand-in for AWS. Nothing here uses the internet."""

import json
from types import SimpleNamespace

import pytest

from aws_price_history import cli, source
from aws_price_history.config import AWS
from aws_price_history.page import Week


class FakeAWS:
    """Answers the pipeline's requests from a folder of price lists."""

    def __init__(self, folder):
        self.folder = folder
        self.status = 200
        self.asked = []

    def request(self, method, url):
        self.asked.append(url)
        service, *rest = url.removeprefix(f"{AWS}/offers/v1.0/aws/").split("/")
        files = {path.stem: path for path in (self.folder / service).glob("*.json")}
        if rest == ["index.json"]:
            body = json.dumps({"versions": {version: {} for version in files}}).encode()
        else:
            version, region, name = rest
            assert (region, name) == ("us-east-1", "index.json")
            body = files[version].read_bytes()
        return SimpleNamespace(status=self.status, data=body)

    def files_asked_for(self):
        """Which price lists were downloaded since the last call."""
        asked, self.asked = self.asked, []
        return sorted(url.split("/")[-3] for url in asked if "us-east-1/index.json" in url)


@pytest.fixture
def aws(raw, monkeypatch):
    fake = FakeAWS(raw)
    monkeypatch.setattr(source, "connect", lambda: fake)
    monkeypatch.setattr(cli, "SERVICES", {"AWSGlue": "Glue", "AmazonS3": "S3"})
    return fake


def versions(raw):
    return sorted(path.stem for path in raw.glob("*/*.json"))


def test_one_run_goes_from_nothing_to_a_page(raw, aws, tmp_path):
    page = tmp_path / "docs" / "index.html"
    cli.run(tmp_path / "data", page, Week.parse("2026-W40"))

    assert aws.files_asked_for() == versions(raw)
    html = page.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert "No existing price moved. 2 new items were listed." in html
    # The cut of April 2025 is in the history below.
    assert "5 prices fell." in html
    assert "Built on" in html and "from 4 price list versions" in html


def test_the_next_run_downloads_nothing_and_says_the_same(aws, tmp_path):
    page = tmp_path / "index.html"
    cli.run(tmp_path / "data", page, Week.parse("2026-W40"))
    first = page.read_text(encoding="utf-8")
    aws.files_asked_for()
    cli.run(tmp_path / "data", page, Week.parse("2026-W40"))

    assert aws.files_asked_for() == []
    assert page.read_text(encoding="utf-8") == first


def test_only_a_new_version_is_downloaded(raw, aws, tmp_path):
    _, newer = sorted((raw / "AWSGlue").glob("*.json"))
    not_out_yet = newer.rename(tmp_path / "later.json")
    page = tmp_path / "index.html"
    cli.run(tmp_path / "data", page, Week.parse("2026-W40"))
    assert "Nothing changed." in page.read_text(encoding="utf-8")
    aws.files_asked_for()

    not_out_yet.rename(newer)
    cli.run(tmp_path / "data", page, Week.parse("2026-W40"))
    assert aws.files_asked_for() == [newer.stem]
    assert "2 new items were listed." in page.read_text(encoding="utf-8")


def test_an_error_from_aws_stops_the_run_and_leaves_the_old_page(aws, tmp_path):
    page = tmp_path / "index.html"
    page.write_text("last week's page", encoding="utf-8")
    aws.status = 403

    with pytest.raises(RuntimeError, match="AWS answered 403"):
        cli.run(tmp_path / "data", page)
    assert page.read_text(encoding="utf-8") == "last week's page"


def test_a_file_that_holds_another_version_is_not_kept(raw, aws, tmp_path):
    older, newer = sorted((raw / "AWSGlue").glob("*.json"))
    newer.write_bytes(older.read_bytes())

    with pytest.raises(ValueError, match="another version"):
        source.download(aws, tmp_path / "data", "AWSGlue", newer.stem)
    assert not list((tmp_path / "data").rglob("*.*"))
