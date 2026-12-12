"""Pydantic schemas. Everything the LLM returns goes through one of these (no free-text parsing)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "any"]
WorkMode = Literal["remote", "hybrid", "onsite", "any"]
Confidence = Literal["High", "Medium", "Low"]
Outlook = Literal["Favourable", "Competitive", "Hard to fill"]
PayPeriod = Literal["annual", "monthly", "daily", "hourly", "unknown"]


# ---------- intake ----------
class HiringRequest(BaseModel):
    role: str = Field(description="Job title as the user means it, e.g. 'Software Engineer'")
    location: str = Field(description="City / region as typed by the user, '' if none")
    country: str = Field(description="Adzuna country code: in, us, gb, ca, au, de, fr, nl, sg, za, br, mx, nz, pl, it, es, at, be, ch")
    seniority: Seniority = "any"
    work_mode: WorkMode = "any"
    currency: Optional[str] = Field(default=None, description="ISO currency the user wants, e.g. INR, USD")
    raw_text: str = ""

    @field_validator("country")
    @classmethod
    def _lower(cls, v: str) -> str:
        return (v or "").strip().lower()


class IntakeAssessment(BaseModel):
    """LLM view of the request: parsed fields + whether we must ask before searching."""
    request: HiringRequest
    is_clear: bool = Field(description="True only if role AND location are specific enough to search")
    ambiguities: list[str] = Field(default_factory=list, description="What is unclear, one short phrase each")
    questions: list[str] = Field(default_factory=list, max_length=3, description="1-3 targeted questions, empty if clear")
    assumptions_if_unanswered: list[str] = Field(
        default_factory=list, description="Most likely interpretation for each ambiguity, used if the user stays vague")


class QA(BaseModel):
    question: str
    answer: str


# ---------- plan ----------
class SearchPlan(BaseModel):
    titles: list[str] = Field(min_length=1, max_length=5, description="1-5 job-title variants employers actually use")
    location: str = Field(description="Adzuna 'where' string; '' means the whole country")
    country: str
    fallback_location: str = Field(default="", description="Broader region to use if the location is too small ('' = country)")
    max_days_old: int = Field(default=30, ge=1, le=180)
    target_postings: int = Field(default=150, ge=20, le=300)
    rationale: str = Field(default="", description="One sentence on why these titles")


# ---------- postings ----------
class Posting(BaseModel):
    id: str
    title: str
    company: str = "Unknown"
    location: str = ""
    created: str = ""
    description: str = ""
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_is_predicted: bool = False
    contract_time: Optional[str] = None
    contract_type: Optional[str] = None
    url: str = ""
    query: str = ""


class PostingAnalysis(BaseModel):
    posting_id: str
    relevant: bool = Field(description="Is this posting really the requested role (not a different job)?")
    skills: list[str] = Field(default_factory=list, max_length=15, description="Concrete skills/tools required, canonical names")
    pay_period: PayPeriod = Field(default="unknown", description="Period of the stated salary if the text says it")
    work_mode: WorkMode = "any"


class BatchAnalysis(BaseModel):
    items: list[PostingAnalysis]


# ---------- brief ----------
class InsightDraft(BaseModel):
    fact_id: str = Field(description="id of the fact this insight is built on")
    statement: str = Field(description="One sentence; any number must come from that fact")


class BriefDraft(BaseModel):
    summary: str = Field(description="2-3 sentences on the market; numbers only from facts")
    insights: list[InsightDraft] = Field(min_length=1, max_length=8)
    suggested_title: str
    top_skills: list[str] = Field(default_factory=list, max_length=6, description="Skills to lead the JD with, from skill facts")
    outlook: Outlook
    outlook_reason: str = Field(description="One line")


class Insight(BaseModel):
    text: str
    confidence: Confidence
    postings: int = Field(description="Number of postings behind this insight")
    fact_id: str


class SalaryBand(BaseModel):
    low: Optional[float] = None
    median: Optional[float] = None
    high: Optional[float] = None
    currency: str
    period: Literal["annual"] = "annual"
    sample_size: int = 0
    note: str = ""


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand
    top_skills: list[str]


class HiringOutlook(BaseModel):
    label: Outlook
    reason: str
    rule_suggestion: Outlook


class RunNotes(BaseModel):
    questions: list[QA] = Field(default_factory=list)
    postings_fetched: int = 0
    postings_analysed: int = 0
    search_retries: int = 0
    search_plan: Optional[SearchPlan] = None
    assumptions: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    data_source: str = "Adzuna API"
    generated_at: str = ""


class MarketBrief(BaseModel):
    role: str
    location: str
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    run_notes: RunNotes
    stats: dict = Field(default_factory=dict, description="The computed numbers every insight traces back to")
