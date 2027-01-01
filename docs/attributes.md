# Rich job attributes

The vocabulary lives in `src/jobsearch/attributes.py`. Codes stay stable while German
labels can change. `TAXONOMY` groups 58 attributes covering career levels, working
hours, flexibility, language, contract type, entry requirements, and benefits.
It is a controlled vocabulary for this project, not a claim to reproduce another
service's classifications.

Each `JobAttribute` observation records a job ID, attribute code, extraction method,
status, exact sanitized evidence spans, rule/model version, and observation time.
Different methods have separate rows, allowing optional crawl-time enrichment
without overwriting deterministic evidence.

## Meaning of a filter

The three observed states are:

* `present`: the extractor found affirmative evidence for this attribute.
* `absent`: the posting explicitly rules it out, such as “Homeoffice ist nicht möglich”.
* `conflicting`: the same posting contains both affirmative and negative signals.

No observation means **unknown**. Unknown and conflicting observations must not
match either an affirmative or an explicit-negative filter. For example, absence of
visa information never means that the employer refuses visa sponsorship.

Education codes are the exception: they are requirements, so “Ohne Studium”
(`attributes_absent=education.university`) also matches ads that state none. Only ads
that require the degree, or contradict themselves, are left out.

Multiple attributes can apply simultaneously. “Vollzeit oder Teilzeit” makes both
working-time options available. In contrast, “Studium oder vergleichbare Erfahrung”
does not make a university degree a strict requirement. Education attributes mean
required qualifications, not something the employer happens to mention.

## Deterministic extraction

`extract_attributes(title, description)` runs after privacy cleaning and never calls
a model or external service. Evidence contains `field`, `text`, `start`, and `end`;
the offsets refer to the sanitized title or description. Rule version
`rules-2026-10-24.2` identifies the behavior used to create an observation.

The rules deliberately prefer missing data over unsupported labels:

* An English posting does not imply “English Only”. Only explicit language-only
  wording produces that attribute.
* Benefits require an offer/benefits context. A car salesperson's duties mentioning
  company cars do not become a company-car benefit.
* A salary and statutory vacation are not automatically financial extras or extra
  vacation. Extra-vacation rules recognize explicit additional days or at least
  thirty days, without pretending all shorter entitlements are equivalent.
* Statutory parental leave is not labeled enhanced parental leave.
* Project management does not imply responsibility for managing people.
* Company sustainability language does not make every advertised job a green job.
* Apprenticeship/internship/working-student rules use the title so requirements for
  previous training do not reclassify an ordinary job as an apprenticeship.
* Scoped negation, optional qualifications, alternatives, and contradictory evidence
  receive separate handling.

These rules do not understand arbitrary German prose. Unusual wording, long-distance
negation, qualifications spread across sections, and conditional benefits can require
additional extraction rules or review. Coverage should be measured on sanitized source
fixtures before presenting filter completeness as a product feature.

## Optional model enrichment

`validate_observation(payload, title, description, method=..., version=...)` accepts
only known codes and supported states, requires one to eight evidence objects, and
checks each excerpt against an exact span in the sanitized source. Evidence may
omit offsets; the validator finds the excerpt and supplies them. Unknown attributes,
fabricated evidence, and evidence referring to a different field are rejected.

This validator proves that an excerpt exists. It cannot prove that the model's claim
is entailed by that excerpt. A model observation therefore retains its own method
and version, and must not silently override explicit rule conflicts or exclusions.
Model extraction belongs in the crawl/enrichment pipeline, never in a search request.

## Persistence and migrations

`src/jobsearch/db/attributes.py` defines `JobAttribute` on the existing SQLAlchemy
`Base`. Import the model when loading application metadata so Alembic autogenerate
includes it. Schema changes use the project's regular generated Alembic revisions;
there is no custom SQL migration or separate migration runner.
