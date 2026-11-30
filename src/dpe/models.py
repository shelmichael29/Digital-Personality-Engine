from enum import StrEnum
from dataclasses import dataclass


class AssetKind(StrEnum):
    PROFILE = "profile"
    REASONING_FRAMEWORK = "reasoning_framework"
    SYSTEM_PROMPT = "system_prompt"
    EVALUATION_PROTOCOL = "evaluation_protocol"
    COLLECTION_PLAN = "collection_plan"
    OTHER = "other"


class SourceType(StrEnum):
    BOOK = "book"
    BOOK_EXCERPT = "book_excerpt"
    ARTICLE = "article"
    INTERVIEW_TRANSCRIPT = "interview_transcript"
    LECTURE = "lecture"
    PODCAST_EPISODE = "podcast_episode"
    PODCAST_FEED = "podcast_feed"
    VIDEO = "video"
    PUBLISHER_DESCRIPTION = "publisher_description"
    PUBLISHER_ANNOUNCEMENT = "publisher_announcement"
    RESEARCH_PAPER = "research_paper"
    BIOGRAPHY = "biography"
    PERSONAL_RECORDING = "personal_recording"
    OTHER = "other"


class Precision(StrEnum):
    DAY = "day"
    MONTH = "month"
    YEAR = "year"
    UNKNOWN = "unknown"
    ONGOING = "ongoing"


class Coverage(StrEnum):
    FULL_TEXT = "full_text"
    REVIEWED_EXCERPT = "reviewed_excerpt"
    ABSTRACT_ONLY = "abstract_only"
    DESCRIPTION_ONLY = "description_only"
    METADATA_ONLY = "metadata_only"
    CATALOG_ONLY = "catalog_only"


class Rights(StrEnum):
    OWNED_LICENSED = "owned_licensed"
    PERMISSION_GRANTED = "permission_granted"
    PUBLIC_DOMAIN = "public_domain"
    OPEN_LICENSE = "open_license"
    PERSONAL_RESEARCH_COPY = "personal_research_copy"
    CONSENTED_PERSONAL = "consented_personal"
    METADATA_ONLY = "metadata_only"
    UNKNOWN = "unknown"


AUTHORIZED_RIGHTS = frozenset(Rights) - {Rights.UNKNOWN, Rights.METADATA_ONLY, Rights.CONSENTED_PERSONAL}


class Acquisition(StrEnum):
    SEED_MIGRATION = "seed_migration"
    LOCAL_IMPORT = "local_import"
    MANUAL_ENTRY = "manual_entry"


class Media(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    TRANSCRIPT = "transcript"


class Method(StrEnum):
    HUMAN = "human"
    PUBLISHER = "publisher"
    ASR = "asr"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class Role(StrEnum):
    SUBJECT = "subject"
    HOST = "host"
    GUEST = "guest"
    NARRATOR = "narrator"
    AUDIENCE = "audience"
    UNKNOWN = "unknown"


class Confidence(StrEnum):
    VERIFIED = "verified"
    HIGH = "high"
    LOW = "low"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class Status(StrEnum):
    DOCUMENTED = "documented"
    PUBLISHER_SUMMARY = "publisher_summary"
    DESCRIPTION_ONLY = "description_only"
    RESEARCH_ABSTRACT = "research_abstract"
    INFERENCE = "inference"


class Review(StrEnum):
    UNREVIEWED = "unreviewed"
    REVIEWED = "reviewed"
    DISPUTED = "disputed"


class Relation(StrEnum):
    SUPPORTS = "supports"
    QUALIFIES = "qualifies"
    CONTRADICTS = "contradicts"


class CaseKind(StrEnum):
    SMOKE = "smoke"
    HOLDOUT = "holdout"


class RunKind(StrEnum):
    SEED = "seed"
    LOCAL_IMPORT = "local_import"
    RECORDING = "recording"


class RunStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    UNCHANGED = "unchanged"


@dataclass
class Span:
    start: int
    end: int
    locator: str
    section: str | None = None
    page: int | None = None
    label: str | None = None
    confidence: str = "not_applicable"
    start_ms: int | None = None
    end_ms: int | None = None
    asr_confidence: float | None = None


class DateBasis(StrEnum):
    RECORDED = "recorded"
    PUBLISHED = "published"
    AIRED = "aired"
    UPLOADED = "uploaded"
    UNKNOWN = "unknown"


class SpeakerBasis(StrEnum):
    LABELED = "labeled"
    SINGLE_SPEAKER_VERIFIED = "single_speaker_verified"
    UNLABELED = "unlabeled"


class UrlKind(StrEnum):
    CANONICAL = "canonical"
    ALT = "alt"


class Completeness(StrEnum):
    FULL = "full"
    PARTIAL = "partial"


class RightsOrigin(StrEnum):
    MANIFEST = "manifest"
    RIGHTS_FILE = "rights_file"
    CLI = "cli"


class TagOrigin(StrEnum):
    CATALOG = "catalog"
    MANIFEST = "manifest"
    CLI = "cli"


class ResponseMode(StrEnum):
    FIRST_PERSON = "first_person"
    THIRD_PERSON = "third_person"
