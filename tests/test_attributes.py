import pytest

from jobsearch.attributes import (
    RULE_VERSION,
    TAXONOMY,
    extract_attributes,
    validate_observation,
)


def statuses(title="", description=""):
    return {item.code: item.status for item in extract_attributes(title, description)}


def test_unknown_is_not_negative():
    assert statuses("Softwareentwickler", "Du entwickelst Anwendungen.") == {}


def test_explicit_levels_hours_and_contract():
    result = statuses("Junior Entwickler in Teilzeit", "Die Festanstellung ist unbefristet.")
    assert result["career.junior"] == "present"
    assert result["hours.part_time"] == "present"
    assert result["contract.permanent"] == "present"
    assert "career.senior" not in result
    assert "contract.fixed_term" not in result


@pytest.mark.parametrize(
    "title,code",
    [
        ("Ausbildung Fachinformatik", "contract.apprenticeship"),
        ("Werkstudent IT", "contract.working_student"),
        ("Praktikum Marketing", "contract.internship"),
        ("Schülerpraktikum im Handwerk", "contract.school_internship"),
        ("Freelance Designer", "contract.freelance"),
    ],
)
def test_entry_contracts_from_title(title, code):
    assert statuses(title)[code] == "present"


def test_apprenticeship_title_does_not_require_vocational_qualification():
    result = statuses("Ausbildung Fachinformatiker", "Wir bilden dich aus.")
    assert "education.vocational" not in result


def test_qualification_alternatives_are_not_strict_requirements():
    result = statuses(description="Abgeschlossenes Studium oder vergleichbare Berufserfahrung.")
    assert "education.university" not in result


def test_degree_preference_is_not_a_requirement():
    assert "education.university" not in statuses(description="Ein Bachelor ist von Vorteil.")


def test_colleague_qualifications_are_not_job_requirements():
    assert "education.university" not in statuses(
        description="In unserem Team arbeiten Bachelor und Master zusammen."
    )


def test_profile_section_establishes_qualification_context():
    assert (
        statuses(description="Dein Profil\nAbitur oder allgemeine Hochschulreife.")[
            "education.abitur"
        ]
        == "present"
    )


def test_degree_explicitly_not_required():
    assert (
        statuses(description="Ein Studium ist nicht erforderlich.")["education.university"]
        == "absent"
    )


def test_explicit_degree_requirements_and_no_qualification():
    assert (
        statuses(description="Abgeschlossenes Studium der Informatik erforderlich.")[
            "education.university"
        ]
        == "present"
    )
    assert (
        statuses(description="Keine formale Ausbildung notwendig.")["education.none_required"]
        == "present"
    )


def test_language_is_not_inferred_from_ad_language():
    result = statuses("Software Engineer", "You develop software with our international team.")
    assert "language.english_only" not in result
    assert "language.german_only" not in result
    assert statuses(description="English-only role.")["language.english_only"] == "present"


@pytest.mark.parametrize(
    "sentence,code",
    [
        ("Keine Reisebereitschaft erforderlich.", "extra.travel"),
        ("Homeoffice ist nicht möglich.", "flex.homeoffice"),
        ("Visa sponsorship is not available.", "extra.visa_sponsorship"),
        ("Teilzeit ist nicht vorgesehen.", "hours.part_time"),
        ("Quereinsteiger sind nicht willkommen.", "extra.career_changer"),
        ("Homeoffice können wir nicht anbieten.", "flex.homeoffice"),
        ("Remote work is not possible.", "flex.remote"),
    ],
)
def test_explicit_negation(sentence, code):
    assert statuses(description=sentence)[code] == "absent"


def test_conflicting_evidence_is_retained():
    result = extract_attributes("Remote Entwickler", "Remote ist nicht möglich.")
    remote = next(item for item in result if item.code == "flex.remote")
    assert remote.status == "conflicting"
    assert {item.field for item in remote.evidence} == {"title", "description"}


def test_inverted_german_sponsorship_negation():
    result = statuses(description="Visa-Sponsoring bieten wir nicht an.")
    assert result["extra.visa_sponsorship"] == "absent"


def test_explicit_exclusion_retains_homeoffice_contradiction():
    description = (
        "Homeoffice ist möglich. An anderer Stelle der Anzeige steht: "
        "Homeoffice ist ausgeschlossen."
    )
    observations = extract_attributes("Projektassistenz", description)
    homeoffice = next(item for item in observations if item.code == "flex.homeoffice")
    assert homeoffice.status == "conflicting"
    assert len(homeoffice.evidence) == 2


def test_job_title_recruiter_is_not_a_contact_section():
    assert statuses("Junior Recruiter")["career.junior"] == "present"


def test_single_working_language_excludes_opposite_only_label():
    result = statuses(description="Unsere einzige Arbeitssprache ist Englisch.")
    assert result["language.english_only"] == "present"
    assert result["language.german_only"] == "absent"


def test_negated_only_language_does_not_imply_opposite_language():
    result = statuses(description="Wir suchen keine English-only Rolle.")
    assert result["language.english_only"] == "absent"
    assert "language.german_only" not in result


def test_explicit_no_travel_and_doctorate_not_required():
    result = statuses(
        description="Es gibt keine Reisetätigkeit. Ein Doktortitel ist keine Voraussetzung."
    )
    assert result["extra.travel"] == "absent"
    assert result["education.phd"] == "absent"


def test_vocational_qualification_and_inverted_benefit_offer():
    result = statuses(
        description=(
            "Eine abgeschlossene Berufsausbildung ist erforderlich. "
            "Als Benefit erhältst du einen Firmenwagen."
        )
    )
    assert result["education.vocational"] == "present"
    assert result["benefit.company_car"] == "present"


def test_not_only_is_not_negative():
    assert statuses(description="Wir bieten nicht nur Homeoffice.")["flex.homeoffice"] == "present"


def test_benefits_require_offer_context():
    assert "benefit.company_car" not in statuses(
        description="Deine Aufgaben\nDu verkaufst Firmenwagen an unsere Kunden."
    )
    assert (
        statuses(description="Deine Benefits\nFirmenwagen und Jobrad.")["benefit.company_car"]
        == "present"
    )


def test_benefit_negation_and_different_scope():
    result = statuses(description="Wir bieten Jobrad, aber keinen Firmenwagen.")
    assert result["benefit.company_bike"] == "present"
    assert result["benefit.company_car"] == "absent"


def test_negation_does_not_cross_contrasting_offer():
    result = statuses(description="Benefits\nKein Firmenwagen, aber Jobrad.")
    assert result["benefit.company_car"] == "absent"
    assert result["benefit.company_bike"] == "present"


def test_generic_vacation_and_salary_not_extra_benefits():
    result = statuses(description="Wir bieten Gehalt und den gesetzlichen Urlaub.")
    assert "benefit.extra_vacation" not in result
    assert "benefit.financial" not in result


def test_sustainability_statement_does_not_make_every_job_green():
    result = statuses("Buchhalter", "Wir bieten sinnstiftende Arbeit mit Fokus auf Nachhaltigkeit.")
    assert result["benefit.sustainability"] == "present"
    assert "extra.green_job" not in result
    assert statuses("Umweltingenieur")["extra.green_job"] == "present"


def test_role_does_not_become_people_management_from_project_management():
    assert "extra.management" not in statuses("Projektmanager", "Du betreibst Projektmanagement.")
    assert statuses("Teamleiter IT")["extra.management"] == "present"


def test_evidence_spans_are_exact_and_sanitized():
    title = "Junior Entwickler"
    description = "Wir bieten Jobrad.\nKontaktperson: Erika Beispiel, erika@example.org"
    observations = extract_attributes(title, description)
    assert observations
    for observation in observations:
        assert observation.method == "rule"
        assert observation.version == RULE_VERSION
        assert observation.code in TAXONOMY
        for evidence in observation.evidence:
            assert "Erika" not in evidence.text
            assert evidence.text in {"title": title, "description": description}[evidence.field]


def test_validate_model_observation_and_reject_fabricated_evidence():
    payload = {
        "code": "flex.remote",
        "status": "present",
        "evidence": [{"field": "description", "text": "Remote möglich"}],
    }
    observation = validate_observation(
        payload, "", "Remote möglich", method="model:test", version="1"
    )
    assert observation.evidence[0].start == 0
    assert observation.evidence[0].end == 14
    payload["evidence"][0]["text"] = "Visa sponsorship available"
    with pytest.raises(ValueError, match="exact span"):
        validate_observation(payload, "", "Remote möglich", method="model:test", version="1")


@pytest.mark.parametrize(
    "updates",
    [
        {"code": "invented.attribute"},
        {"status": "probably"},
        {"evidence": []},
        {"evidence": [{"field": "company_name", "text": "Remote"}]},
    ],
)
def test_reject_invalid_model_observation(updates):
    payload = {
        "code": "flex.remote",
        "status": "present",
        "evidence": [{"field": "description", "text": "Remote"}],
        **updates,
    }
    with pytest.raises(ValueError):
        validate_observation(payload, "", "Remote", method="model:test", version="1")
