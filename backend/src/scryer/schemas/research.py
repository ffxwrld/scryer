from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ResearchLang = Literal["en", "pl"]
ResearchMode = Literal["AI_VERIFIED", "EVIDENCE_ONLY"]
ResearchReasonCode = Literal[
    "LLM_NOT_CONFIGURED",
    "LLM_DAILY_BUDGET_EXCEEDED",
    "LLM_CIRCUIT_OPEN",
    "LLM_UPSTREAM_UNAVAILABLE",
    "LLM_INVALID_OUTPUT",
]
ClaimConfidence = Literal["high", "medium", "low"]
EvidenceSourceType = Literal[
    "market_metrics",
    "anomaly_event",
    "sec_cluster",
    "sec_form4",
    "sec_filing",
]
DisclaimerCode = Literal["DECISION_SUPPORT_ONLY"]


class ResearchBriefRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lang: ResearchLang = "en"
    force_refresh: bool = False


class EvidenceSourceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_type: EvidenceSourceType
    title: str
    published_at: int | None = None
    summary: str
    accession_number: str | None = None
    source_url: str | None = None


class ResearchClaimDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str
    source_ids: list[str]
    confidence: ClaimConfidence


class ResearchBriefResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    lang: ResearchLang
    mode: ResearchMode
    reason_code: ResearchReasonCode | None = None
    cached: bool
    evidence_hash: str
    generated_at: int
    model: str | None = None
    disclaimer_code: DisclaimerCode = "DECISION_SUPPORT_ONLY"
    bull_insufficient_evidence: bool
    bear_insufficient_evidence: bool
    rejected_claims_count: int = Field(default=0, ge=0)
    bull_points: list[ResearchClaimDTO]
    bear_points: list[ResearchClaimDTO]
    sources: list[EvidenceSourceDTO]


class RawLlmClaimOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str
    source_ids: list[str]
    confidence: ClaimConfidence = "medium"


class RawLlmBriefOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bull_points: list[RawLlmClaimOutput] = Field(default_factory=list)
    bear_points: list[RawLlmClaimOutput] = Field(default_factory=list)
