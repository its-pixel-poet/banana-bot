"""The business areas Bananas sorts its knowledge into (the branches of the mind map)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Area:
    key: str
    name: str
    section: str                      # heading in context/company-brief.md
    tags: tuple[str, ...]             # minutes tags that belong here
    words: tuple[str, ...]            # words that place a decision or question here
    hint: str
    fields: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)


def default_areas() -> list[Area]:
    return [
        Area("snapshot", "Company", "Snapshot", ("other",),
             ("company", "stage", "business line", "brand", "positioning"),
             "Run the onboarding interview, or fill in Snapshot in the company brief."),
        Area("team", "Team", "Team", ("hiring",),
             ("hire", "hiring", "editor", "freelanc", "team", "role", "intern", "salary", "workload"),
             "Tell Bananas who does what, and talk about hiring or roles in a call."),
        Area("money", "Funding and runway", "Funding and runway", ("finance",),
             ("runway", "funding", "cash", "cost", "expense", "invest", "loan", "budget", "profit", "margin",
              "revenue", "burn"),
             "Add monthly costs and runway to the brief; discuss cash flow in a call."),
        Area("offer", "What we sell", "What we sell", ("product", "pricing"),
             ("price", "pricing", "retainer", "package", "reel", "video", "deliver", "revision", "product",
              "feature", "tool", "subscription", "₹", "rupee", "per month"),
             "Describe your packages, prices and time per project in the brief."),
        Area("market", "Market and customers", "Market and competition", ("marketing", "sales", "clients"),
             ("client", "customer", "lead", "sales", "pitch", "proposal", "competitor", "market", "instagram",
              "outreach", "referral", "campaign", "marketing", "city"),
             "Name competitors, target industries and where clients come from."),
        Area("goals", "Goals", "Goals", (),
             ("goal", "target", "milestone", "quarter", "this year", "next year", "12 months", "3 months"),
             "Write down 3-month and 12-month goals in the brief."),
        Area("admin", "Admin and legal", "Admin and constraints", ("admin-legal",),
             ("gst", "tax", "bank", "registration", "invoice", "contract", "legal", "compliance", "agreement"),
             "Add registration, tax and banking basics, and any hard constraints."),
        Area("risks", "Risks", "Key risks", (),
             ("risk", "worry", "concern", "threat", "churn", "depend", "fail"),
             "List the top risks in the brief; Bananas will track them across meetings."),
    ]




def area_names() -> dict[str, str]:
    return {a.key: a.name for a in default_areas()}


def place(text: str, tags: list[str] | tuple[str, ...] = (), areas: list[Area] | None = None) -> list[Area]:
    """The area(s) a piece of knowledge belongs to, by its words, else by its meeting's tags."""
    areas = areas if areas is not None else default_areas()
    low = (text or "").lower()
    hits = [a for a in areas if any(w in low for w in a.words)]
    if hits:
        return hits[:2]
    return [a for a in areas if set(tags) & set(a.tags)][:1]
