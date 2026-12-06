from __future__ import annotations

from enum import StrEnum


class OrganizationRole(StrEnum):
    OWNER = "owner"
    MEMBER = "member"


class ProjectRole(StrEnum):
    EDITOR = "editor"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class SessionRevocationReason(StrEnum):
    USER_LOGOUT = "user_logout"
    ADMINISTRATIVE = "administrative"
    CREDENTIAL_CHANGE = "credential_change"


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class SecurityAction(StrEnum):
    REGISTER = "register"
    LOGIN = "login"
    LOGOUT = "logout"
    TOKEN_REJECTED = "token_rejected"
    CREATE_ORGANIZATION = "create_organization"
    UPDATE_ORGANIZATION = "update_organization"
    ADD_ORGANIZATION_MEMBER = "add_organization_member"
    CHANGE_ORGANIZATION_MEMBER = "change_organization_member"
    REMOVE_ORGANIZATION_MEMBER = "remove_organization_member"
    CREATE_PROJECT = "create_project"
    UPDATE_PROJECT = "update_project"
    ADD_PROJECT_MEMBER = "add_project_member"
    CHANGE_PROJECT_MEMBER = "change_project_member"
    REMOVE_PROJECT_MEMBER = "remove_project_member"
    AUTHORIZATION_DENIED = "authorization_denied"
    UPLOAD_DOCUMENT = "upload_document"
    UPLOAD_DOCUMENT_VERSION = "upload_document_version"
    RETRY_INGESTION = "retry_ingestion"
    CANCEL_INGESTION = "cancel_ingestion"
    INGESTION_TERMINAL_FAILURE = "ingestion_terminal_failure"
    REPROCESS_EXTRACTION = "reprocess_extraction"
    EXTRACTION_COMPLETED = "extraction_completed"
    REQUEST_INDEXING = "request_indexing"
    CANCEL_INDEXING = "cancel_indexing"
    INDEXING_COMPLETED = "indexing_completed"
    INDEXING_FAILED = "indexing_failed"
    CREATE_CONVERSATION = "create_conversation"
    SUBMIT_QUESTION = "submit_question"
    VIEW_ANSWER = "view_answer"
    VIEW_CITATION = "view_citation"
    DELETE_DOCUMENT_VERSION = "delete_document_version"
    DELETE_PROJECT = "delete_project"


class DocumentRole(StrEnum):
    PROJECT_SPECIFICATION = "project_specification"
    PROJECT_SPECIFICATION_REVISION = "project_specification_revision"
    REFERENCE_STANDARD = "reference_standard"
    TENDER = "tender"
    OTHER = "other"


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    CANCELLED = "cancelled"


class IngestionErrorCategory(StrEnum):
    VALIDATION = "validation"
    STORAGE = "storage"
    DISPATCH = "dispatch"
    TIMEOUT = "timeout"
    TRANSIENT_DEPENDENCY = "transient_dependency"
    PERMANENT_PROCESSING = "permanent_processing"
    PARSER_NOT_IMPLEMENTED = "parser_not_implemented"
    CANCELLED = "cancelled"


class RequirementModality(StrEnum):
    MUST = "must"
    SHOULD = "should"
    MAY = "may"
    PROHIBITED = "prohibited"
    UNKNOWN = "unknown"


class ExtractionMethod(StrEnum):
    RULE = "rule"
    MODEL = "model"
    HUMAN = "human"
    IMPORT = "import"


class ConfidenceState(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class ValidationState(StrEnum):
    UNVALIDATED = "unvalidated"
    VALID = "valid"
    INVALID = "invalid"
    NEEDS_REVIEW = "needs_review"


class ReviewState(StrEnum):
    UNREVIEWED = "unreviewed"
    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"


class ConflictType(StrEnum):
    VALUE = "value"
    UNIT = "unit"
    MODALITY = "modality"
    SCOPE = "scope"
    REVISION = "revision"


class ConflictResolutionState(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class ReviewAction(StrEnum):
    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM_SAFE = "system_safe"


class RetrievalMethod(StrEnum):
    LEXICAL = "lexical"
    DENSE = "dense"
    HYBRID = "hybrid"
    RERANKED = "reranked"
    FUSED = "fused"
    FUSED_RERANKED = "fused_reranked"


class IndexingStatus(StrEnum):
    QUEUED = "queued"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALE = "stale"


class EmbeddingStatus(StrEnum):
    PENDING = "pending"
    COMPLETE = "complete"
    FAILED = "failed"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AnswerState(StrEnum):
    SUCCESS = "success"
    REFUSAL = "refusal"
    CLARIFICATION = "clarification"
    FAILURE = "failure"


class EvaluationSplit(StrEnum):
    DEVELOPMENT = "development"
    HELD_OUT = "held_out"


class EvaluationOutcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"


class FailureCategory(StrEnum):
    RETRIEVAL = "retrieval"
    GROUNDING = "grounding"
    CITATION = "citation"
    REFUSAL = "refusal"
    DATA = "data"
    INFRASTRUCTURE = "infrastructure"
    OTHER = "other"


class QueryIntent(StrEnum):
    DIRECT_FACT = "direct_fact"
    LOCATION = "location"
    LIST = "list"
    COMPARISON = "comparison"
    SYNTHESIS = "synthesis"
    CONFLICT = "conflict"
    MISSING_INFORMATION = "missing_information"
    REVISION = "revision"
    FOLLOW_UP = "follow_up"
    UNANSWERABLE = "unanswerable"
