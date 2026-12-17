import re

import pytest

import solver
from solver.version import info, problems


@pytest.mark.parametrize("version", ["0.2.1", "0.3.0", "1.0.0", "0.2.10"])
def test_raised_version_with_same_compat_passes(version):
    assert problems(version, 1, "0.2.0", 1) == []


@pytest.mark.parametrize("version", ["0.2.0", "0.1.9", "0.1.10"])
def test_version_not_raised_fails(version):
    assert len(problems(version, 1, "0.2.0", 1)) == 1


def test_versions_compare_as_integers():
    assert problems("0.10.0", 1, "0.9.0", 1) == []
    assert problems("0.9.0", 1, "0.10.0", 1) != []


@pytest.mark.parametrize("version", ["0.3.0", "1.0.0"])
def test_compat_raised_with_minor_or_major_raised_passes(version):
    assert problems(version, 2, "0.2.0", 1) == []


def test_compat_raised_with_only_patch_raised_fails():
    assert len(problems("0.2.1", 2, "0.2.0", 1)) == 1


def test_compat_raised_without_any_raise_reports_both():
    assert len(problems("0.2.0", 2, "0.2.0", 1)) == 2


def test_info_reports_package_version_and_compat():
    v = info()
    assert set(v) == {"version", "commit", "dirty", "compat"}
    assert v["version"] == solver.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", v["version"])
    assert v["compat"] == solver.COMPAT
