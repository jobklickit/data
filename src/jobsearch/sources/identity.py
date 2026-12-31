"""Keep an established source identity when a single URL-identified posting moves."""

from collections.abc import Mapping, Sequence
from dataclasses import replace

from jobsearch.sources.base import SourceJob
from jobsearch.sources.urls import safe_url


class PostingIdentities:
    def __init__(self, known: Mapping[str, str]):
        self.known = known
        self.aliases = dict(known)

    def merge(
        self,
        jobs: dict[str, SourceJob],
        incoming: Sequence[SourceJob],
        requested: str,
        actual: str,
        *,
        allow_rebind: bool,
    ) -> None:
        actual = safe_url(actual)
        for job in incoming:
            # Explicit requisition IDs and ambiguous multi-posting documents stay distinct.
            if (
                allow_rebind
                and len(incoming) == 1
                and job.source_job_id == job.canonical_url == actual
            ):
                established = self.known.get(requested) or self.aliases.get(actual)
                if established is not None:
                    self.aliases[actual] = established
                    # A newly discovered URL may have been fetched before its old redirect.
                    previous = jobs.get(actual)
                    if previous is not None and previous.canonical_url == actual:
                        jobs.pop(actual)
                    job = replace(job, source_job_id=established)
            jobs[job.source_job_id] = job
