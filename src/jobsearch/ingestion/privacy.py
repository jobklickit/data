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
# What a WordPress page builder leaves in the JobPosting when the site never renders it:
# [vc_row type="in_container"], [/et_pb_text], [job_title]. The raw blocks hold encoded HTML.
RAW_BLOCK = re.compile(r"\[(vc_raw_(?:html|js))\b[^\[\]]*\][^\[\]]*\[/\1\]", re.I)
SHORTCODE = re.compile(
    r"\[(?P<end>/)?(?P<name>[a-z][\w-]*)"
    r"(?:(?P<attributes>\s[^\[\]=]*=\s*[\"'“”„″][^\[\]]*)|\s*/?)\]",
    re.I,
)
# A builder's heading stands in an attribute: [vc_custom_heading text="Ihre Aufgaben"].
HEADING = re.compile(
    r"(?<![\w-])(?:text|title|heading)\s*=\s*"
    r"(?:\"([^\"]*)\"|'([^']*)'|[“”„″]([^“”„″]*)[“”„″])",
    re.I,
)


def strip_shortcodes(value: str) -> str:
    """The text without page builder markup, its headings on lines of their own. Only a closing
    tag or quoted attributes prove a shortcode; without one, "[Remote]" and "[all_genders]" are
    the employer's own words."""
    if "[" not in value:
        return value
    value = RAW_BLOCK.sub("\n", value)
    found = list(SHORTCODE.finditer(value))
    if not any(tag["end"] or tag["attributes"] for tag in found):
        return value
    closed = {tag["name"].lower() for tag in found if tag["end"]}

    def drop(tag: re.Match) -> str:
        name = tag["name"].lower()
        if attributes := tag["attributes"]:
            # clean_lines() has to cut here as well: the name follows in the next block.
            if CONTACT.search(attributes) or HONORIFIC_CONTACT.search(attributes):
                return "\nAnsprechpartner\n"
            if "btn" in name or "button" in name:
                return "\n"
            return "\n".join(["", *("".join(found) for found in HEADING.findall(attributes)), ""])
        return "\n" if tag["end"] or "_" in name or name in closed else tag[0]

    return SHORTCODE.sub(drop, value)


def clean_text(value: str, *, remove_contact_sections: bool = True) -> str:
    """Conservatively discard contact sections; raw payloads must never reach storage."""
    # Some ads have a NUL inside a word (karriere.autoklaiber.de); PostgreSQL then refuses
    # the whole board.
    value = strip_shortcodes(html.unescape(html.unescape(value)).replace("\x00", ""))
    soup = BeautifulSoup(value, "html.parser")
    for node in soup(["script", "style", "noscript", "iframe"]):
        node.decompose()
    for node in soup.find_all(["br", "p", "li", "div", "h1", "h2", "h3", "h4"]):
        node.insert_after("\n")
    text = soup.get_text(" ")
    return clean_lines(text, remove_contact_sections=remove_contact_sections)


def clean_lines(text: str, *, remove_contact_sections: bool = True) -> str:
    """Plain text up to the contact section, without personal addresses and phone numbers."""
    lines = []
    for line in text.splitlines():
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
