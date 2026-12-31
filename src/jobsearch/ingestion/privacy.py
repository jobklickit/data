import html
import re

from bs4 import BeautifulSoup

EMAIL = re.compile(r"\b[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
PHONE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s()/.-]*|\(?0\d{2,5}\)?[\s/.-]*)"
    r"(?:\d[\s()/.-]*){5,}\d"
)
CONTACT = re.compile(
    r"ansprechpartner|ansprechperson|kontaktperson|dein(?:e)? kontakt|ihr(?:e)? kontakt|"
    r"contact person|dein(?:e)? recruiter|your recruiter|recruiting contact|"
    r"bei fragen|fragen (?:zur|zu deiner|zu ihrer)|bewerbung(?:en)? (?:an|per)|"
    r"^\s*(?:kontakt|contact)\s*[:?]?\s*$",
    re.I,
)
GENERIC_EMAILS = {
    "jobs",
    "job",
    "career",
    "careers",
    "karriere",
    "recruiting",
    "bewerbung",
    "bewerbungen",
    "hr",
    "personal",
    "ausbildung",
}
HONORIFIC_CONTACT = re.compile(r"\b(?i:herrn?|frau|mr\.?|ms\.?)\s+[A-ZÄÖÜ][a-zäöüß]+")


def clean_text(value: str, *, remove_contact_sections: bool = True) -> str:
    """Conservatively discard contact sections; raw payloads must never reach storage."""
    # Some ads have a NUL inside a word (karriere.autoklaiber.de); PostgreSQL then refuses
    # the whole board.
    value = html.unescape(html.unescape(value)).replace("\x00", "")
    soup = BeautifulSoup(value, "html.parser")
    for node in soup(["script", "style", "noscript", "iframe"]):
        node.decompose()
    for node in soup.find_all(["br", "p", "li", "div", "h1", "h2", "h3", "h4"]):
        node.insert_after("\n")
    lines = []
    for line in soup.get_text(" ").splitlines():
        line = " ".join(line.split())
        if remove_contact_sections and (CONTACT.search(line) or HONORIFIC_CONTACT.search(line)):
            break
        line = EMAIL.sub(
            lambda m: m[0] if m[0].split("@")[0].lower() in GENERIC_EMAILS else "", line
        )
        line = PHONE.sub("", line)
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines)[:40_000]
