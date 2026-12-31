"""Conservative heading-based extraction from already cleaned job descriptions."""

import re

# Match the entire heading, never a keyword somewhere in a paragraph.
_TASKS = re.compile(
    r"(?:(?:das sind |zu )?(?:deine?|ihre?|unsere?) )?"
    r"(?:aufgaben(?:feld|schwerpunkte)?|tätigkeiten|tätigkeitsfeld|"
    r"verantwortlichkeiten|mission|rolle|aufgabengebiet|aufgabenbereich)"
    r"(?: bei uns| gehören| sind| als [^.!?:]{1,65}| in (?:der|unserer) einrichtung)?|"
    r"(?:dein|ihr) auftrag bei uns|was du bei uns (?:machst|bewegst)|"
    r"(?:your |key |your key |main )?(?:responsibilities|duties|tasks|role)|"
    r"about the role|what you['’]ll (?:do|be doing)|what you will do|"
    r"(?:vos |tes |votre )?(?:missions?|responsabilités|tâches|rôle)|"
    r"(?:le tue )?(?:mansioni|responsabilità|attività)|cosa farai",
    re.I,
)
_REQUIREMENTS = re.compile(
    r"(?:(?:ihre?|deine?|unsere?) )?(?:profil|anforderungen|qualifikation(?:en)?|"
    r"voraussetzungen|kompetenzen|kenntnisse|stärken)|"
    r"(?:das )?(?:bringst du mit|bringen sie mit|solltest du mitbringen|sollten sie mitbringen)|"
    r"du bringst mit|sie bringen mit|was (?:du|sie) mitbring(?:st|en)(?: solltest| sollten)?|"
    r"damit überzeugst du uns|sie überzeugen uns|darüber freuen wir uns|wen wir suchen|"
    r"(?:your |minimum |preferred |required |basic |desired |key )?"
    r"(?:requirements|qualifications|skills|profile|experience)|"
    r"what you bring|what we(?:['’]re| are) looking for|who you are|about you|"
    r"(?:votre |ton )?profil(?: recherché| requis)?|compétences(?: requises)?|"
    r"requisiti(?: richiesti| preferenziali)?|il tuo profilo|competenze",
    re.I,
)
_STOP = re.compile(
    r"(?:(?:deine?|ihre?|unsere?|corporate|your|our) )?(?:benefits|vorteile|angebot|"
    r"leistungen|bewerbung|kontakt|ansprechpartner)(?: im überblick| für dich| für sie)?|"
    r"(?:das )?(?:bieten wir|wir bieten)(?: dir| ihnen)?|was wir(?: dir| ihnen)? bieten|"
    r"das können wir (?:dir|ihnen) bieten|das bekommst du von uns|"
    r"darauf (?:kannst du dich|können sie sich) freuen|das kannst du (?:von uns )?erwarten|"
    r"über uns|wer wir sind|mehr über uns|noch fragen|interesse(?: geweckt)?|"
    r"haben wir (?:dein|ihr) interesse geweckt|jetzt bewerben|so geht es weiter|"
    r"wir freuen uns (?:auf|über) (?:dich|sie|(?:deine|ihre) (?:online-)?bewerbung)|"
    r"(?:what )?we offer|about us|who we are|how to apply|apply now|equal opportunity|"
    r"nos avantages|avantages|nous (?:vous )?offrons|ce que nous offrons|postuler|"
    r"cosa offriamo|offriamo|benefit|candidatura",
    re.I,
)
_AMBIGUOUS = re.compile(
    r"das erwartet (?:dich|sie)(?: bei uns| in der ausbildung)?|"
    r"was (?:dich|sie) (?:bei uns )?erwartet",
    re.I,
)
_PERKS = re.compile(
    r"urlaubstage|tage urlaub|vergütung|attraktives gehalt|jobticket|weiterbildungsmöglichkeiten|"
    r"altersvorsorge|flexible arbeitszeiten|jahressonderzahlung|jobrad|rabatte|willkommensprämie",
    re.I,
)


def _heading(line: str) -> tuple[str, str] | None:
    head, _, inline = line.partition(":")
    if len(head) > 110:
        return None
    head = head.strip(" •#*–-!?.")
    # Decorated headings such as "Aufgaben – Was dich erwartet".
    label = re.split(r"\s+[–—-]\s+", head, maxsplit=1)[0].strip()
    for name, pattern in (
        ("other", _STOP),
        ("tasks", _TASKS),
        ("requirements", _REQUIREMENTS),
        ("ambiguous", _AMBIGUOUS),
    ):
        if pattern.fullmatch(label):
            return name, inline.strip()
    return None


def sections(description: str) -> tuple[str, str]:
    """Return duties and qualifications. Callers retain the original if neither is found."""
    parts: dict[str, list[str]] = {"tasks": [], "requirements": []}
    lines = [" ".join(line.split()) for line in description.splitlines() if line.strip()]
    section = "other"
    for i, line in enumerate(lines):
        if heading := _heading(line):
            section, line = heading
            if section == "ambiguous":
                # "Das erwartet dich" can introduce either duties or perks.
                sample = [line] if line else []
                for following in lines[i + 1 : i + 4]:
                    if _heading(following):
                        break
                    sample.append(following)
                section = "other" if _PERKS.search(" ".join(sample)) else "tasks"
        if section in parts and line:
            parts[section].append(line)
    return "\n".join(parts["tasks"]), "\n".join(parts["requirements"])
