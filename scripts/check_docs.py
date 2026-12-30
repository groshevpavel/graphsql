"""Проверка внутренних ссылок и якорей собранного сайта."""

from html.parser import HTMLParser
from os.path import normpath
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Links(HTMLParser):
    """
    Индекс ссылок и идентификаторов одной страницы.
    """

    def __init__(self) -> None:
        """
        Подготовить коллекции ссылок и якорей.
        """

        super().__init__()
        self.links: list[str] = []
        self.anchors: set[str] = set()

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        """
        Учесть ресурсы, навигацию и якоря документа.
        """

        for name, value in attrs:
            if not value:
                continue
            if name == "id":
                self.anchors.add(value)
            if name == "src" or (name == "href" and tag in {"a", "link"}):
                self.links.append(value)


def main() -> None:
    """
    Проверить все локальные переходы относительно пути GitHub Pages.
    """

    root = Path("site").resolve()
    pages: dict[Path, Links] = {}
    files = set(root.rglob(pattern="*"))
    for page in files:
        if page.suffix != ".html":
            continue
        parser = Links()
        parser.feed(data=page.read_text(encoding="utf-8"))
        parser.close()
        pages[page] = parser

    if root / "index.html" not in pages:
        raise SystemExit("Missing index.html")
    for page, links in pages.items():
        for link in links.links:
            url = urlsplit(url=link)
            if url.scheme or url.netloc:
                continue

            path = unquote(string=url.path)
            dest = page if not path else page.parent / path
            if path.startswith("/graphsql/"):
                dest = root / path.removeprefix("/graphsql/")

            dest = Path(normpath(path=dest))
            if dest / "index.html" in pages:
                dest /= "index.html"

            if not dest.is_relative_to(root) or dest not in files:
                raise SystemExit(f"{page} has a missing link to {link}")
            if url.fragment and dest in pages:
                anchor = unquote(string=url.fragment)
                if anchor not in pages[dest].anchors:
                    raise SystemExit(f"{page} has a missing anchor in {link}")

    print(f"Checked links on {len(pages)} HTML pages")


if __name__ == "__main__":
    main()
