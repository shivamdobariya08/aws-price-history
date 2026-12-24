import json
import shutil
from pathlib import Path

import pytest

from aws_price_history.changes import build_price_lists, find_changes
from aws_price_history.parse import parse

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def files():
    """The parsed files of one sample, oldest first."""

    def load(name):
        paths = sorted((SAMPLES / name).glob("*.json"))
        return [parse(json.loads(path.read_text(encoding="utf-8"))) for path in paths]

    return load


@pytest.fixture
def price_lists(files):
    def load(name):
        return build_price_lists(row for file in files(name) for row in file.rows)

    return load


@pytest.fixture
def changes(price_lists):
    """What the detector makes of one sample."""

    def load(name):
        return find_changes(price_lists(name))

    return load


@pytest.fixture
def raw(tmp_path):
    """A folder like data/raw, with two versions each of two services."""
    folder = tmp_path / "raw"
    shutil.copytree(SAMPLES / "glue_6_arrives", folder / "AWSGlue")
    shutil.copytree(SAMPLES / "s3_price_cut", folder / "AmazonS3")
    return folder
