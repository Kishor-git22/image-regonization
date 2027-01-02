"""The Art Institute's free text, made safe to store: descriptions come as HTML, artists as loose lines."""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from html.parser import HTMLParser

BLOCKS = frozenset({"p", "div", "blockquote", "table", "tr", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6"})
# A few records hold tags that were escaped by mistake, such as "&lt;BR&gt;".
ESCAPED_TAG = re.compile(r"&lt;(/?(?:br|big|p|em|i|b|strong)\s*/?)&gt;", re.IGNORECASE)

# Names of groups: the years beside one belong to a person it is named after, or to a business.
GROUP = re.compile(
    r"&|\b(and|et|unknown|anonymous|workshop|circle|follower|school|studio|style|manner|imitator|pupil|after|family|brothers|sons"
    r"|company|compagnie|co|firm|press)\b",
    re.IGNORECASE,
)
TWO_PEOPLE = re.compile(r"&|;|\b(and|or)\b(?! (?:his )?(?:workshop|studio|after)\b)", re.IGNORECASE)
LEADING_JOIN = re.compile(r"^[\s,;]*(?:(?:and|or)\b)?", re.IGNORECASE)
# A bracket is about a person's life only when it holds a number: "Nadar (Gaspard Tournachon)" is a name.
NAME_AND_BIO = re.compile(r"(.*?)\(([^()]*\d[^()]*)\)")
GENERATION = frozenset({"i", "ii", "iii", "iv", "elder", "younger", "jr", "sr"})
SMALL_WORDS = frozenset({"the", "of", "de", "da", "di", "van", "von", "der", "le", "la", "called"})

# Stands in for "(?)" while brackets are read; a year the museum doubts is not stored.
DOUBT = "\ufffd"
_YEAR = r"(?:(?:c\.|ca\.|about)\s*)?(\d{4})"
# Only a nationality and places may stand before the years. Anything else there ("active 1600-1650",
# "founded 1837", "born before 1750-c. 1810") means they are not a life. What follows a life does not change it.
_BEFORE = (
    r"(?![^\d]*\b(?:active|flourished|fl|working|worked|documented|recorded|mentioned|founded|established"
    r"|before|after|by|until|since|possibly|probably|from(?!\s+[^\W\d]))\b)(?:[^\d]*[,\s])?"
)
_THEN = r"(?:, active\b.*)?"
_LIFE = rf"{_YEAR}\s*[-–—]\s*{_YEAR}"
LIFE = re.compile(rf"{_BEFORE}{_LIFE}{_THEN}", re.IGNORECASE)
BORN = re.compile(rf"{_BEFORE}(?:born|b\.)\s+{_YEAR}{_THEN}", re.IGNORECASE)
DIED = re.compile(rf"{_BEFORE}(?:died|d\.)\s+{_YEAR}", re.IGNORECASE)
LIFE_SPAN = range(21, 111)
# "British, active in France, 1839-1899" is a life, "German, active London, 1800-1805" is not. The
# length tells them apart in the museum's file.
LIFE_ABROAD = re.compile(rf"[^\W\d][^\d,]*, (?:active|worked) (?:in )?[^\W\d][^\d,]*, {_LIFE}", re.IGNORECASE)
LIFE_ABROAD_SPAN = range(40, 111)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")
        elif tag in BLOCKS:
            self.parts.append("\n\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        # The museum also writes "</br>", which browsers read as a line break.
        self.handle_starttag(tag, [])

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        self.parts.append(re.sub(r"\s+", " ", data))


def plain_text(html: str | None) -> str | None:
    """The text without tags: a blank line between paragraphs, every word kept. None when empty."""
    if not html:
        return None
    html = ESCAPED_TAG.sub(r"<\1>", html)
    if not re.search(r"</?(?:p|br)\b", html, re.IGNORECASE):
        # Without markup for lines, the line breaks in the text itself are the real ones.
        html = html.replace("\n", "<br>")
    parser = _Text()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts).replace("\xad", "")
    text = re.sub(r" *\n *", "\n", re.sub(r" {2,}", " ", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip() or None


def _words(name: str) -> list[str]:
    """Words to compare names by: no accents, case, punctuation or bracketed other names."""
    plain = unicodedata.normalize("NFKD", re.sub(r"\([^()]*\)", " ", name)).casefold()
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return [word for word in re.findall(r"[^\W_]+", plain) if word not in SMALL_WORDS]


def _same_person(title: str, name: str) -> bool:
    """Whether `name` from the display text is the artist in `title`; spellings differ a little."""
    wanted, found = _words(title), _words(name)
    generations = [{word for word in words if word in GENERATION} for words in (wanted, found)]
    if all(generations) and generations[0] != generations[1]:
        return False
    wanted = [word for word in wanted if word not in GENERATION]
    if not wanted or wanted[-1] not in found:
        return False
    # A last name that comes first is a turned-around name ("Nash, Frederick") or another person: "Gillian
    # James" is not "James Gillray". Only the same words in another order are the same person.
    turned_around = found[0] == wanted[-1] and len(found) > 1 and not GROUP.search(wanted[-1])
    if turned_around and not set(wanted) <= set(found):
        return False
    others = [word for word in found if word != wanted[-1]]
    # "Hendric" and "Hendrick", "Benjamin" and "B.": a shared start is enough beside the same last name.
    return len(wanted) == 1 or any(
        word[:3] == other[:3] or word[0] == other for word in wanted[:-1] for other in others
    )


def _people(display: str) -> list[tuple[str, str | None]]:
    """Each name in the display text with the words about that person, in order."""
    lines = [line.strip() for line in display.replace("(?)", DOUBT).splitlines() if line.strip()]
    people: list[tuple[str, str | None]] = []
    for index, line in enumerate(lines):
        pairs = NAME_AND_BIO.findall(line)
        if pairs:
            people += [(LEADING_JOIN.sub("", name).strip(), bio.strip()) for name, bio in pairs]
        else:
            following = lines[index + 1] if index + 1 < len(lines) else None
            people.append((line, following if following and not NAME_AND_BIO.search(following) else None))
    return people


def _years(bio: str) -> tuple[int | None, int | None]:
    for pattern, spans in ((LIFE, LIFE_SPAN), (LIFE_ABROAD, LIFE_ABROAD_SPAN)):
        if life := pattern.fullmatch(bio):
            birth, death = int(life[1]), int(life[2])
            return (birth, death) if death - birth in spans else (None, None)
    if born := BORN.fullmatch(bio):
        return int(born[1]), None
    if died := DIED.fullmatch(bio):
        return None, int(died[1])
    return None, None


def artist_life(title: str, display: str | None) -> tuple[str | None, int | None, int | None]:
    """The artist's own line, birth year and death year. Years are left out unless they are clearly theirs.

    `artist_display` has two common shapes, "Name\\nFrench, 1820-1880" and one
    "Name (French, 1820-1880)" per line, where later lines name printers, publishers or the
    artist of the original.
    """
    for name, bio in _people(display or ""):
        if not _same_person(title, name):
            continue
        if not bio:
            return None, None, None
        shared = GROUP.search(title) or TWO_PEOPLE.search(name)
        return bio.replace(DOUBT, "(?)"), *((None, None) if shared else _years(bio))
    return None, None, None


def one_bio(name: str, bios: Iterable[str | None]) -> str | None:
    """The one line to store for an artist whose works word it differently: the most common.

    "Unknown artist" and groups stand for many people, so when their lines differ none is right.
    """
    counted = Counter(bio for bio in bios if bio)
    if not counted or (len(counted) > 1 and GROUP.search(name)):
        return None
    return min(counted, key=lambda bio: (-counted[bio], bio))
