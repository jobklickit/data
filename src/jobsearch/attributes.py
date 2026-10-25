"""Evidence-backed job attributes, extracted locally from sanitized posting text."""

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal

from jobsearch.ingestion.privacy import clean_text

RULE_VERSION = "rules-2026-10-24.2"
Status = Literal["present", "absent", "conflicting"]
TextField = Literal["title", "description"]


@dataclass(frozen=True)
class AttributeDefinition:
    code: str
    group: str
    label: str


@dataclass(frozen=True)
class Evidence:
    field: TextField
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class AttributeObservation:
    code: str
    status: Status
    evidence: tuple[Evidence, ...]
    method: str = "rule"
    version: str = RULE_VERSION

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# Stable codes are independent of display labels and source-specific ATS terminology.
_DEFINITIONS = [
    ("career.entry", "career", "Berufseinsteiger"),
    ("career.junior", "career", "Junior"),
    ("career.experienced", "career", "Berufserfahren"),
    ("career.senior", "career", "Senior"),
    ("hours.full_time", "hours", "Vollzeit"),
    ("hours.part_time", "hours", "Teilzeit"),
    ("hours.minijob", "hours", "Minijob"),
    ("flex.homeoffice", "flexibility", "Mit Homeoffice"),
    ("flex.remote", "flexibility", "Remote"),
    ("language.german_only", "language", "Nur Deutsch"),
    ("language.english_only", "language", "English Only"),
    ("contract.permanent", "contract", "Festanstellung"),
    ("contract.fixed_term", "contract", "Befristeter Vertrag"),
    ("contract.apprenticeship", "contract", "Ausbildung"),
    ("contract.internship", "contract", "Praktikum"),
    ("contract.working_student", "contract", "Werkstudent"),
    ("contract.freelance", "contract", "Freelance"),
    ("contract.school_internship", "contract", "Schülerpraktikum"),
    ("extra.career_changer", "other", "Quereinsteiger"),
    ("extra.management", "other", "Management"),
    ("extra.green_job", "other", "Green Job"),
    ("extra.visa_sponsorship", "other", "Visa Sponsorship"),
    ("extra.travel", "other", "Reisebereitschaft"),
    ("education.phd", "education", "Doktor / PhD erforderlich"),
    ("education.university", "education", "Universitätsabschluss erforderlich"),
    ("education.vocational", "education", "Berufsausbildung erforderlich"),
    ("education.abitur", "education", "Abitur erforderlich"),
    ("education.none_required", "education", "Keine formale Ausbildung notwendig"),
    ("benefit.financial", "benefits_financial", "Gehalt & finanzielle Extras"),
    ("benefit.workation_sabbatical", "benefits_time", "Workation & Sabbatical"),
    ("benefit.extra_vacation", "benefits_time", "Mehr Urlaubstage"),
    ("benefit.flexible_work", "benefits_flexibility", "Flexibles Arbeiten"),
    ("benefit.mental_health", "benefits_health", "Mentale Gesundheitsförderung"),
    ("benefit.fitness", "benefits_health", "Gesundheits- & Fitnessangebote"),
    ("benefit.meals", "benefits_health", "Gratis oder vergünstigte Mahlzeiten"),
    ("benefit.ergonomics", "benefits_health", "Ergonomischer Arbeitsplatz"),
    ("benefit.training", "benefits_growth", "Weiterbildungsangebote"),
    ("benefit.career_growth", "benefits_growth", "Karriere- und Weiterentwicklung"),
    ("benefit.mentoring", "benefits_growth", "Mentoring & Coaching"),
    ("benefit.varied_tasks", "benefits_growth", "Abwechslungsreiche Aufgaben"),
    ("benefit.family_friendly", "benefits_family", "Familienfreundlichkeit"),
    ("benefit.parental_leave", "benefits_family", "Zusätzliche Elternzeit"),
    ("benefit.childcare", "benefits_family", "Kinderbetreuung"),
    ("benefit.job_security", "benefits_family", "Sicherer Arbeitsplatz"),
    ("benefit.company_car", "benefits_mobility", "Firmenwagen"),
    ("benefit.company_bike", "benefits_mobility", "Firmenfahrrad"),
    ("benefit.parking_commuting", "benefits_mobility", "Parkplatz & Pendelvorteile"),
    ("benefit.public_transport", "benefits_mobility", "Öffi-Tickets"),
    ("benefit.equipment", "benefits_workplace", "Moderne Technikausstattung"),
    ("benefit.modern_office", "benefits_workplace", "Modernes Büro"),
    ("benefit.startup_culture", "benefits_team", "Startup-Atmosphäre"),
    ("benefit.discounts", "benefits_team", "Mitarbeiterrabatte"),
    ("benefit.snacks_drinks", "benefits_team", "Snacks & Getränke"),
    ("benefit.team_events", "benefits_team", "Team-Events & Ausflüge"),
    ("benefit.relaxed_culture", "benefits_team", "Lockere Unternehmenskultur"),
    ("benefit.meaningful_work", "benefits_purpose", "Sinnstiftende Arbeit"),
    ("benefit.sustainability", "benefits_purpose", "Fokus auf Nachhaltigkeit"),
    ("benefit.nonprofit", "benefits_purpose", "Gemeinnützige Ausrichtung"),
]
TAXONOMY = {code: AttributeDefinition(code, group, label) for code, group, label in _DEFINITIONS}


@dataclass(frozen=True)
class _Rule:
    code: str
    pattern: str
    fields: tuple[TextField, ...] = ("title", "description")
    benefit: bool = False
    education: bool = False
    negation_only: bool = False
    implies_absent: bool = False


_RULES = [
    _Rule(
        "career.entry",
        r"\bberufseinsteig\w*|\bberufsanfänger\w*|\bentry[- ]level\b|"
        r"\bohne berufserfahrung\b|\bkeine berufserfahrung (?:notwendig|erforderlich|nötig)",
    ),
    _Rule("career.junior", r"\bjunior\b"),
    _Rule(
        "career.experienced",
        r"\bberufserfahren\w*|\bmehrjährige\w* berufserfahrung\b|"
        r"\bexperienced professional\w*",
    ),
    _Rule("career.senior", r"\bsenior\b"),
    _Rule("hours.full_time", r"\bvollzeit\w*|\bfull[- ]time\b"),
    _Rule("hours.part_time", r"\bteilzeit\w*|\bpart[- ]time\b"),
    _Rule("hours.minijob", r"\bminijob\w*|\bgeringfügige beschäftigung\b"),
    _Rule("flex.homeoffice", r"\bhome[- ]?office\b|\bhybrid(?:es|e|en)? (?:arbeiten|work)\b"),
    _Rule("flex.remote", r"\bremote\b|\bortsunabhängig\w* (?:arbeiten|tätigkeit)\b"),
    _Rule("language.german_only", r"\b(?:nur|ausschließlich) deutsch\b|\bgerman[- ]only\b"),
    _Rule(
        "language.english_only",
        r"\b(?:nur|ausschließlich) englisch\b|\benglish[- ]only\b|"
        r"\bonly english\b|\beinzig\w* arbeitssprache (?:ist\s+)?englisch\b",
    ),
    _Rule(
        "language.german_only",
        r"\b(?:nur|ausschließlich) englisch\b|\benglish[- ]only\b|"
        r"\bonly english\b|\beinzig\w* arbeitssprache (?:ist\s+)?englisch\b",
        implies_absent=True,
    ),
    _Rule(
        "language.english_only",
        r"\b(?:nur|ausschließlich) deutsch\b|\bgerman[- ]only\b",
        implies_absent=True,
    ),
    _Rule(
        "contract.permanent",
        r"\bunbefristet\w*|\bfestanstellung\b|\bpermanent (?:contract|employment)\b",
    ),
    _Rule("contract.fixed_term", r"\bbefristet\w*|\bfixed[- ]term\b"),
    _Rule(
        "contract.apprenticeship",
        r"\bausbildung(?:splatz)?\b|\bauszubild\w*|\bazubi\w*|"
        r"\bapprenticeship\b",
        fields=("title",),
    ),
    _Rule("contract.internship", r"\bpraktik(?:um|ant)\w*|\binternship\b", fields=("title",)),
    _Rule("contract.working_student", r"\bwerkstudent\w*|\bworking student\b", fields=("title",)),
    _Rule("contract.freelance", r"\bfreelanc\w*|\bfreiberuflich\w*"),
    _Rule(
        "contract.school_internship",
        r"\bschülerpraktik\w*|\bschuelerpraktik\w*|"
        r"\bschool internship\b",
        fields=("title",),
    ),
    _Rule("extra.career_changer", r"\bquereinsteig\w*|\bcareer changer\w*"),
    _Rule(
        "extra.management",
        r"\bteamleit\w*|\babteilungsleit\w*|\bgeschäftsführ\w*|"
        r"\bhead of\b|\bpersonalverantwortung\b|\bdisziplinarische führung\b",
    ),
    _Rule(
        "extra.green_job",
        r"\bgreen job\w*|\bklimaschutzmanager\w*|\bumweltingenieur\w*|"
        r"\bumwelttechniker\w*|\bsolarteur\w*|\bwindenergieanlagen(?:techniker|monteur)\w*",
        fields=("title",),
    ),
    _Rule(
        "extra.visa_sponsorship",
        r"\bvisa[- ]sponsor\w*|\bvisum(?:sponsoring|unterstützung)\b|"
        r"\bunterstütz\w* (?:\w+ ){0,3}(?:visum|visa)\b|\bwork permit sponsorship\b",
    ),
    _Rule(
        "extra.travel",
        r"\b(?:reisebereitschaft|reisetätigkeit|dienstreisen)\b|"
        r"\btravel (?:required|requirement|willingness)\b|"
        r"\bbereitschaft zu (?:\w+ ){0,2}dienstreisen\b",
    ),
    _Rule(
        "education.phd",
        r"\b(?:abgeschlossene )?promotion\b|\bph\.?d\.?\b|\bdoktor(?:grad|titel)\b",
        fields=("description",),
        education=True,
    ),
    _Rule(
        "education.university",
        r"\b(?:abgeschlossen\w*|erfolgreich absolviert\w*) (?:\w+ ){0,2}studium\b|"
        r"\bhochschulabschluss\b|\buniversitätsabschluss\b|\buniversity degree\b|"
        r"\b(?:bachelor|master)(?:abschluss|['’]s degree)?\b",
        fields=("description",),
        education=True,
    ),
    _Rule(
        "education.vocational",
        r"\b(?:abgeschlossen\w*|erfolgreich absolviert\w*) (?:\w+ ){0,3}(?:berufs)?ausbildung\b|"
        r"\bberufsabschluss\b|\bcompleted vocational training\b",
        fields=("description",),
        education=True,
    ),
    _Rule(
        "education.abitur",
        r"\babitur\b|\b(?:allgemeine )?hochschulreife\b",
        fields=("description",),
        education=True,
    ),
    _Rule(
        "education.none_required",
        r"\bkeine (?:formale )?(?:ausbildung|qualifikation) (?:notwendig|erforderlich|nötig)\b|"
        r"\bohne (?:formalen? )?(?:abschluss|ausbildung)\b|"
        r"\bno (?:formal )?qualifications? required\b",
        fields=("description",),
    ),
    _Rule(
        "education.university",
        r"\bstudium\b|\bdegree\b",
        fields=("description",),
        education=True,
        negation_only=True,
    ),
    _Rule(
        "education.vocational",
        r"\b(?:berufs)?ausbildung\b",
        fields=("description",),
        education=True,
        negation_only=True,
    ),
]

_BENEFIT_PATTERNS = {
    "financial": r"weihnachtsgeld|urlaubsgeld|betriebliche altersvorsorge|aktienoption\w*|"
    r"gewinnbeteiligung|bonuszahlung\w*|stock options|pension contribution",
    "workation_sabbatical": r"\bworkation\b|\bsabbatical\w*",
    "extra_vacation": r"\bzusätzliche\w* urlaub\w*|\bextra (?:holiday|vacation)\w*|"
    r"\b(?:3\d|[4-9]\d) (?:tage|days) (?:urlaub|vacation|holiday)\b",
    "flexible_work": (
        r"flexible\w* arbeitszeit\w*|gleitzeit|vertrauensarbeitszeit|"
        r"flexible working hours"
    ),
    "mental_health": r"mental(?:e|en)? gesundheit|psychologische beratung|mental health|"
    r"employee assistance program",
    "fitness": (
        r"fitness(?:studio|angebot|zuschuss)?|urban sports|wellpass|betriebssport|"
        r"gesundheitsangebot\w*"
    ),
    "meals": r"(?:gratis|kostenlose\w*|vergünstigte\w*) (?:mahlzeit\w*|mittagessen)|"
    r"free lunch|meal (?:subsidy|allowance)",
    "ergonomics": (
        r"ergonomisch\w* arbeitspl(?:atz|ätze)|ergonomic (?:desk|workplace)|"
        r"höhenverstellbare\w* schreibtisch"
    ),
    "training": r"weiterbildungs(?:angebot|budget|möglichkeit)\w*|fortbildung\w*|training budget|"
    r"learning budget|professional development budget",
    "career_growth": (
        r"karriere(?:chance|entwicklung|möglichkeit)\w*|aufstiegsmöglichkeit\w*|"
        r"career (?:growth|development)"
    ),
    "mentoring": r"\bmentoring\b|\bcoaching\b|\bmentor(?:en)?programm\b",
    "varied_tasks": r"abwechslungsreiche\w* (?:aufgabe\w*|tätigkeit\w*)|varied (?:tasks|work)",
    "family_friendly": (
        r"familienfreundlich\w*|family[- ]friendly|"
        r"vereinbarkeit von familie und beruf"
    ),
    "parental_leave": r"(?:zusätzliche|verlängerte|großzügige) elternzeit|enhanced parental leave|"
    r"paid parental leave beyond",
    "childcare": r"kinderbetreuung|betriebskita|kita[- ]?zuschuss|childcare",
    "job_security": r"sicherer arbeitsplatz|sichere arbeitsplätze|job security",
    "company_car": r"firmenwagen|dienstwagen|company car",
    "company_bike": r"firmenfahrrad|dienstrad|jobrad|bike leasing|company bike",
    "parking_commuting": (
        r"(?:kostenlose\w*|eigene\w*) parkpl(?:atz|ätze)|parkplatz|"
        r"fahrtkostenzuschuss|pendlerzuschuss|"
        r"commut(?:ing|er) allowance|free parking"
    ),
    "public_transport": r"jobticket|deutschlandticket|öpnv[- ]?zuschuss|öffi[- ]?ticket|"
    r"public (?:transport|transit) (?:pass|ticket|subsidy)",
    "equipment": r"moderne\w* (?:technikausstattung|hardware|arbeitsgeräte)|modern equipment|"
    r"macbook|laptop (?:deiner wahl|of your choice)",
    "modern_office": r"moderne\w* büro\w*|modern office",
    "startup_culture": r"start[- ]?up[- ]?(?:atmosphäre|kultur|culture)|startup atmosphere",
    "discounts": r"mitarbeiterrabatt\w*|personalrabatt\w*|employee discount\w*|corporate benefits",
    "snacks_drinks": r"(?:kostenlose\w*|gratis|free) (?:snacks|getränke|drinks|kaffee|coffee)|"
    r"obstkorb|snacks und getränke",
    "team_events": r"team[- ]?events?|teamausflüge|betriebsausflüge|company outings",
    "relaxed_culture": r"lockere\w* unternehmenskultur|informal (?:company )?culture|du[- ]kultur",
    "meaningful_work": r"sinnstiftende\w* arbeit|sinnvolle\w* tätigkeit|meaningful work",
    "sustainability": (
        r"fokus auf nachhaltigkeit|engagement für nachhaltigkeit|"
        r"commitment to sustainability"
    ),
    "nonprofit": (
        r"gemeinnützige\w* (?:organisation|ausrichtung|unternehmen)|"
        r"non[- ]profit (?:organisation|organization)"
    ),
}
_RULES.extend(
    _Rule("benefit." + code, pattern, fields=("description",), benefit=True)
    for code, pattern in _BENEFIT_PATTERNS.items()
)

_BENEFIT_HEADING = re.compile(
    r"^(?:deine|ihre|unsere|your|our)?\s*(?:benefits|vorteile|extras|"
    r"was wir (?:dir |ihnen )?bieten)\b|"
    r"^wir bieten(?: dir| ihnen)?\b|^we offer\b",
    re.I,
)
_OTHER_HEADING = re.compile(
    r"^(?:dein(?:e)?|ihr(?:e)?|your)?\s*(?:aufgaben|profil|qualifikationen|"
    r"requirements|responsibilities)\b|"
    r"^was (?:du|sie) mitbring",
    re.I,
)
_OFFER = re.compile(
    r"wir (?:bieten|bezuschussen|übernehmen|unterstützen)|du (?:erhältst|bekommst|profitierst)|"
    r"sie (?:erhalten|bekommen|profitieren)|we (?:offer|provide|cover)|you (?:get|receive)|"
    r"deine benefits|your benefits|als benefit|erhältst du|erhalten sie",
    re.I,
)
_ALTERNATIVE_EDUCATION = re.compile(
    r"\b(?:oder|or|alternativ)\b.{0,90}(?:erfahrung|experience|ausbildung|studium|abschluss|"
    r"qualifikation|qualification|degree)|\b(?:wünschenswert|von vorteil|preferred|nice.to.have)\b",
    re.I,
)
_REQUIREMENT_HEADING = re.compile(
    r"^(?:dein(?:e)?|ihr(?:e)?|your)?\s*(?:profil|qualifikationen|requirements)\b",
    re.I,
)
_REQUIREMENT_CONTEXT = re.compile(
    r"abgeschlossen\w*|erforderlich|voraussetz\w*|notwendig|nötig|benötig\w*|required|"
    r"\bmust\b|du (?:hast|bringst|verfügst)|sie (?:haben|bringen|verfügen)|"
    r"we require|you (?:have|hold|need)",
    re.I,
)
_PRE_NEGATION = re.compile(
    r"\b(?:kein(?:e|en|er|es|em)?|ohne|nicht|no|without|not)\s+(?:[\w-]+\s+){0,4}$",
    re.I,
)
_POST_NEGATION = re.compile(
    r"^\s*(?:(?:und|and|oder|or)\s+[\w-]+\s*){0,2}"
    r"(?:(?:arbeit|arbeiten|work|working|option|options)\s+)?"
    r"(?:(?:ist|sind|wird|werden|is|are|steht|stehen|gibt es|können wir|bieten wir|will|can)\s+)?"
    r"(?:(?:aktuell|derzeit|grundsätzlich|currently)\s+)?"
    r"(?:nicht|not|kein(?:e|en|er|es|em)?)\s+(?:\w+\s+){0,2}"
    r"(?:möglich|angeboten|anbieten|vorgesehen|enthalten|erforderlich|notwendig|nötig|muss|"
    r"available|provided|required|supported|offered|possible|allowed|permitted|"
    r"willkommen|welcome|voraussetzung|an\b|zur verfügung)",
    re.I,
)
_POST_EXCLUSION = re.compile(
    r"^\s*(?:(?:ist|sind|bleibt|is|are)\s+)?"
    r"(?:ausgeschlossen|unmöglich|unavailable|prohibited)\b",
    re.I,
)


def _negative(text: str, start: int, end: int) -> bool:
    before, after = text[max(0, start - 80) : start], text[end : end + 100]
    # Negation does not cross a contrast or comma-separated independent claim.
    before = re.split(r",\s*|\b(?:aber|jedoch|however|but|sondern)\b", before, flags=re.I)[-1]
    # "nicht nur Homeoffice" is an affirmation, not an exclusion.
    before = re.sub(r"\b(?:nicht nur|not only)\s*$", "", before, flags=re.I)
    return bool(
        _PRE_NEGATION.search(before)
        or _POST_NEGATION.search(after)
        or _POST_EXCLUSION.search(after)
    )


def _chunks(text: str):
    offset, benefit_section, requirement_section = 0, False, False
    for line in text.splitlines(keepends=True):
        if _BENEFIT_HEADING.search(line.strip()):
            benefit_section = True
            requirement_section = False
        elif _OTHER_HEADING.search(line.strip()):
            benefit_section = False
            requirement_section = bool(_REQUIREMENT_HEADING.search(line.strip()))
        for part in re.finditer(r"[^\n;.!?]+(?:[.!?](?!\s|$)[^\n;.!?]+)*", line):
            clause = part.group().strip()
            if clause:
                left = part.start() + len(part.group()) - len(part.group().lstrip())
                yield clause, offset + left, benefit_section, requirement_section
        offset += len(line)


def extract_attributes(title: str, description: str) -> list[AttributeObservation]:
    """Extract explicit evidence. Omission never creates a negative observation."""
    texts: dict[TextField, str] = {
        "title": clean_text(title, remove_contact_sections=False),
        "description": clean_text(description),
    }
    matches: dict[str, list[tuple[Status, Evidence]]] = {}
    for field, text in texts.items():
        for clause, offset, benefit_section, requirement_section in _chunks(text):
            for rule in _RULES:
                if field not in rule.fields:
                    continue
                if rule.benefit and not (benefit_section or _OFFER.search(clause)):
                    continue
                if rule.education and _ALTERNATIVE_EDUCATION.search(clause):
                    continue  # An alternative/preference is not a mandatory qualification.
                if rule.education and not (
                    requirement_section or _REQUIREMENT_CONTEXT.search(clause)
                ):
                    continue
                for match in re.finditer(rule.pattern, clause, re.I):
                    status: Status = "absent" if _negative(clause, *match.span()) else "present"
                    if rule.implies_absent:
                        if status == "absent":
                            continue
                        status = "absent"
                    if rule.negation_only and status != "absent":
                        continue
                    start = max(0, match.start() - 200)
                    end = min(len(clause), match.end() + 200)
                    evidence = Evidence(field, clause[start:end], offset + start, offset + end)
                    matches.setdefault(rule.code, []).append((status, evidence))
    result = []
    for code, rows in sorted(matches.items()):
        states = {status for status, _ in rows}
        status = "conflicting" if len(states) > 1 else rows[0][0]
        evidence = tuple(dict.fromkeys(item for _, item in rows))
        result.append(AttributeObservation(code, status, evidence))
    return result


def validate_observation(
    payload: Mapping[str, Any],
    title: str,
    description: str,
    *,
    method: str,
    version: str,
) -> AttributeObservation:
    """Validate optional enrichment output against the exact sanitized source text.

    This proves provenance, not semantic entailment. A model claim remains a model claim.
    """
    code, status = payload.get("code"), payload.get("status")
    if not isinstance(code, str) or code not in TAXONOMY:
        raise ValueError("Unknown attribute code")
    if not isinstance(status, str) or status not in {"present", "absent", "conflicting"}:
        raise ValueError("Unsupported attribute status")
    if not method or not version or len(method) > 200 or len(version) > 200:
        raise ValueError("Extraction method/version required")
    texts = {
        "title": clean_text(title, remove_contact_sections=False),
        "description": clean_text(description),
    }
    evidence_payload = payload.get("evidence")
    if not isinstance(evidence_payload, list) or not 1 <= len(evidence_payload) <= 8:
        raise ValueError("One to eight evidence spans are required")
    evidence = []
    for item in evidence_payload:
        if not isinstance(item, Mapping):
            raise ValueError("Evidence must contain field and text")
        field, quote = item.get("field"), item.get("text")
        if (
            not isinstance(field, str)
            or field not in texts
            or not isinstance(quote, str)
            or not quote.strip()
            or len(quote) > 800
        ):
            raise ValueError("Invalid evidence field/text")
        source = texts[field]
        start = item.get("start", source.find(quote))
        end = item.get("end", start + len(quote) if isinstance(start, int) else -1)
        if (
            type(start) is not int
            or type(end) is not int
            or start < 0
            or end > len(source)
            or source[start:end] != quote
        ):
            raise ValueError("Evidence must be an exact span of sanitized source text")
        evidence.append(Evidence(field, quote, start, end))
    return AttributeObservation(code, status, tuple(evidence), method, version)
