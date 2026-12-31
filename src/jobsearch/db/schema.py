"""Register all models for Alembic autogeneration."""

from jobsearch.db.attributes import JobAttribute
from jobsearch.db.enrichment import DecisionAudit, ExtractionRun, ExtractionUsage
from jobsearch.db.models import Base

metadata = Base.metadata
__all__ = ["metadata", "JobAttribute", "ExtractionRun", "ExtractionUsage", "DecisionAudit"]
