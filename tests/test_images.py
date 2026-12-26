"""A registry's failure is retried, then the next source is tried; every image is pinned."""

import re
import subprocess

import pytest

from tests import images
from tests.images import Image, RegistryUnavailable, pull

IMG = Image("img:1", "sha256:" + "a" * 64, ("first.example/img", "second.example/img"))


class FakeDocker:
    """Answers `docker image inspect` and `docker pull` from a script of exit codes."""

    def __init__(self, present: set[str], pulls: dict[str, list[int]]) -> None:
        self.present, self.pulls, self.pulled = present, pulls, []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        ref = command[-1]
        if command[1] == "image":
            code = 0 if ref in self.present else 1
        else:
            self.pulled.append(ref.split("@")[0])
            code = self.pulls[ref.split("@")[0]].pop(0)
        return subprocess.CompletedProcess(command, code, "", "Data limit exceeded\n")


def test_an_image_already_here_is_not_pulled() -> None:
    docker = FakeDocker({f"second.example/img@{IMG.digest}"}, {})
    assert pull(IMG, runner=docker, sleep=lambda _: None) == f"second.example/img@{IMG.digest}"
    assert docker.pulled == []


def test_a_brief_failure_is_retried_on_the_same_source() -> None:
    docker, waited = FakeDocker(set(), {"first.example/img": [1, 0]}), []
    assert pull(IMG, runner=docker, sleep=waited.append).startswith("first.example/img@")
    assert waited == [5.0]


def test_a_source_that_keeps_failing_gives_way_to_the_next_one() -> None:
    docker = FakeDocker(set(), {"first.example/img": [1, 1, 1], "second.example/img": [0]})
    ref = pull(IMG, runner=docker, sleep=lambda _: None)
    assert ref == f"second.example/img@{IMG.digest}"  # same digest, so the same bytes
    assert docker.pulled == ["first.example/img"] * 3 + ["second.example/img"]


def test_every_source_failing_ends_in_one_clear_line() -> None:
    docker = FakeDocker(set(), {"first.example/img": [1, 1, 1], "second.example/img": [1, 1, 1]})
    with pytest.raises(RegistryUnavailable, match=r"could not pull img:1 in 6 tries: Data limit"):
        pull(IMG, runner=docker, sleep=lambda _: None)


def test_every_test_image_is_pinned_by_digest() -> None:
    pinned = [v for v in vars(images).values() if isinstance(v, Image)]
    assert len(pinned) == 4
    for image in pinned:
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", image.digest), image.tag
        assert image.sources, image.tag
        for source in image.sources:  # a repository only: the digest is the one pin
            assert "@" not in source and ":" not in source.split("/")[-1], source
