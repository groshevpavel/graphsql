"""Verify release archives and select the target package index."""

import re
import tarfile
import zipfile

from argparse import ArgumentParser
from email.parser import BytesParser
from pathlib import Path
from typing import Literal


type Target = Literal["check", "testpypi", "pypi"]
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(rc{NUMBER})?")


def target(
    version: str,
    tag: str | None,
) -> Target:
    """
    Choose an index only when the release tag matches the package version.
    """

    if tag is None:
        return "check"
    match = VERSION.fullmatch(string=version)
    if not match or tag != f"v{version}":
        raise SystemExit("Expected vX.Y.Z or vX.Y.ZrcN matching the package")

    return "testpypi" if match.group(1) else "pypi"


def check_metadata(
    data: bytes,
    version: str,
) -> None:
    """
    Check the package name, version, license and repository URL.
    """

    meta = BytesParser().parsebytes(
        text=data,
        headersonly=True,
    )
    for key, value in (
        ("Name", "graphsql"),
        ("Version", version),
        ("License-Expression", "MIT"),
        ("Requires-Python", ">=3.12"),
    ):
        if meta.get_all(name=key) != [value]:
            raise SystemExit(f"Unexpected {key}")

    urls = meta.get_all(
        name="Project-URL",
        failobj=[],
    )
    if "Repository, https://github.com/groshevpavel/graphsql" not in urls:
        raise SystemExit("Unexpected repository")


def verify(version: str) -> None:
    """
    Check the archive file lists and compare each file with its source.
    """

    root = Path("dist")
    stem = f"graphsql-{version}"
    wheel = root / f"{stem}-py3-none-any.whl"
    source = root / f"{stem}.tar.gz"
    if set(root.iterdir()) != {wheel, source}:
        raise SystemExit("Expected one wheel and one source distribution")

    files = list(Path("src/graphsql").glob(pattern="*.py"))
    files.append(Path("src/graphsql/py.typed"))
    metadata = f"{stem}.dist-info"
    allowed = {
        f"{metadata}/METADATA",
        f"{metadata}/WHEEL",
        f"{metadata}/RECORD",
        f"{metadata}/licenses/LICENSE",
    }
    with zipfile.ZipFile(file=wheel) as package:
        for path in files:
            name = path.relative_to("src").as_posix()
            allowed.add(name)
            if package.read(name=name) != path.read_bytes():
                raise SystemExit(f"Wheel mismatch at {name}")

        if sorted(package.namelist()) != sorted(allowed):
            raise SystemExit("Unexpected wheel contents")
        check_metadata(
            data=package.read(name=f"{metadata}/METADATA"),
            version=version,
        )

    for name in (
        ".gitignore",
        "README.md",
        "LICENSE",
        "pyproject.toml",
        "CHANGELOG.md",
    ):
        files.append(Path(name))

    with tarfile.open(
        name=source,
        mode="r:gz",
    ) as archive:
        expected = [f"{stem}/PKG-INFO"]
        for path in files:
            name = f"{stem}/{path.as_posix()}"
            expected.append(name)
            stream = archive.extractfile(member=name)
            if stream is None or stream.read() != path.read_bytes():
                raise SystemExit(f"Source mismatch at {name}")

        if sorted(archive.getnames()) != sorted(expected):
            raise SystemExit("Unexpected source contents")
        info = archive.extractfile(member=f"{stem}/PKG-INFO")
        if info is None:
            raise SystemExit("Missing PKG-INFO")
        check_metadata(
            data=info.read(),
            version=version,
        )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--tag")
    args = parser.parse_args()
    verify(version=args.version)
    print(
        target(
            version=args.version,
            tag=args.tag,
        )
    )
