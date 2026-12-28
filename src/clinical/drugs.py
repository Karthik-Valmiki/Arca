"""2-tier deterministic drug normalizer (Tier 1 RxNorm lookup + Tier 2 regex fallback)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from clinical.config import (
    RULE_N_DRUG_CODE_DESC_MISMATCH,
    RULE_N_DRUG_REGEX_FALLBACK,
    RULE_N_DRUG_UNKNOWN,
)

TIER1_RXNORM = "tier1_rxnorm"
TIER2_REGEX = "tier2_regex"
TIER_UNKNOWN = "unknown"

_BRAND_TAG_RE = re.compile(r"\[[^\]]*\]")
_BRAND_TO_GENERICS: dict[str, tuple[str, ...]] = {
    "glucophage": ("metformin",),
    "fortamet": ("metformin",),
    "glumetza": ("metformin",),
    "riomet": ("metformin",),
    "janumet": ("metformin", "sitagliptin"),
}
_BRAND_TOKEN_RE = re.compile(
    r"\b(" + "|".join(re.escape(brand) for brand in _BRAND_TO_GENERICS) + r")(?:\s+xr)?\b",
    re.IGNORECASE,
)
_REG_PREFIX_RE = re.compile(r"\b(?:NDA|ANDA)\d+\b", re.IGNORECASE)
_DURATION_PREFIX_RE = re.compile(r"\b\d+\s*HR\b", re.IGNORECASE)
_DOSE_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:MG|MCG|G|ML|L|UNT|UNIT|MEQ|MMOL|HR|ACTUAT|%)"
    r"(?:\s*/\s*\d+(?:\.\d+)?\s*(?:MG|MCG|G|ML|L|UNT|UNIT|MEQ|MMOL|HR|ACTUAT|%)|/\S+)?\b",
    re.IGNORECASE,
)
_LEADING_QTY_RE = re.compile(r"^\s*\d+(?:\.\d+)?\s+")
_ABUSE_DETERRENT_RE = re.compile(r"\babuse[- ]deterrent\b", re.IGNORECASE)

_DOSAGE_FORMS_RE = re.compile(
    r"\b(?:"
    r"extended[- ]release\s+oral\s+tablet|"
    r"delayed[- ]release\s+oral\s+capsule|"
    r"extended[- ]release\s+oral\s+capsule|"
    r"delayed[- ]release\s+oral\s+tablet|"
    r"extended[- ]release|"
    r"delayed[- ]release|"
    r"metered\s+dose\s+inhaler|"
    r"dry\s+powder\s+inhaler|"
    r"injectable\s+suspension|"
    r"injectable\s+solution|"
    r"inhalation\s+solution|"
    r"inhalant\s+solution|"
    r"oral\s+suspension|"
    r"oral\s+solution|"
    r"chewable\s+tablet|"
    r"oral\s+tablet|"
    r"oral\s+capsule|"
    r"mucosal\s+spray|"
    r"topical\s+cream|"
    r"transdermal\s+patch|"
    r"transdermal\s+system|"
    r"prefilled\s+syringe|"
    r"pen\s+injector|"
    r"auto[- ]injector|"
    r"drug\s+implant|"
    r"intrauterine\s+system|"
    r"vaginal\s+ring|"
    r"tablet|capsule|injection|solution|suspension|inhaler|"
    r"chewable|cream|ointment|patch|transdermal|suppository|"
    r"spray|syringe|implant|system"
    r")\b",
    re.IGNORECASE,
)

_SALT_WORDS: frozenset[str] = frozenset(
    {
        "hydrochloride",
        "hydrocholoride",
        "hcl",
        "sodium",
        "potassium",
        "calcium",
        "maleate",
        "tartrate",
        "fumarate",
        "sulfate",
        "besylate",
        "succinate",
        "mesylate",
        "citrate",
        "acetate",
        "phosphate",
        "bromide",
        "chloride",
        "monohydrate",
        "dihydrate",
        "propionate",
    }
)

_STANDALONE_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$")


@dataclass(frozen=True)
class DrugNormResult:
    """Normalized drug result for a distinct (CODE, DESCRIPTION) pair."""

    code_trimmed: str
    description: str | None
    generic_name: str
    generic_ingredients: list[str]
    drug_norm_tier: str
    audit_rule_code: str | None


@lru_cache(maxsize=1)
def load_rxnorm_lookup() -> dict[str, dict[str, object]]:
    """Load committed Tier 1 RxNorm generic lookup JSON."""
    data_text = (
        resources.files("clinical.data")
        .joinpath("rxnorm_generics.json")
        .read_text(encoding="utf-8")
    )
    raw = json.loads(data_text)
    normalized: dict[str, dict[str, object]] = {}
    for code, entry in raw.items():
        ingredients = sorted({str(item).strip().lower() for item in entry["generic_ingredients"] if str(item).strip()})
        generic_name = " + ".join(ingredients) if ingredients else "unknown"
        normalized[str(code).strip()] = {
            "generic_name": generic_name,
            "generic_ingredients": ingredients,
        }
    return normalized


def _clean_ingredient_fragment(fragment: str) -> str:
    text = fragment.strip().lower()
    text = re.sub(r"[^a-z0-9\s\-]+", " ", text)
    tokens = [tok for tok in text.split() if tok and not _STANDALONE_NUM_RE.match(tok)]
    while len(tokens) > 1 and tokens[-1] in _SALT_WORDS:
        tokens.pop()
    return " ".join(tokens).strip()


def normalize_description_regex(description: str | None) -> list[str]:
    """Tier 2 deterministic regex cleaner extracting sorted generic ingredients."""
    raw = description or ""
    has_metformin = "metformin" in raw.lower()
    ingredients: set[str] = set()
    for brand_match in _BRAND_TOKEN_RE.findall(raw):
        ingredients.update(_BRAND_TO_GENERICS[brand_match.lower()])

    cleaned = _BRAND_TAG_RE.sub(" ", raw)
    cleaned = _BRAND_TOKEN_RE.sub(" ", cleaned)
    cleaned = _REG_PREFIX_RE.sub(" ", cleaned)
    cleaned = _ABUSE_DETERRENT_RE.sub(" ", cleaned)
    cleaned = _DURATION_PREFIX_RE.sub(" ", cleaned)
    cleaned = _DOSE_RE.sub(" ", cleaned)
    cleaned = _DOSAGE_FORMS_RE.sub(" ", cleaned)

    parts = re.split(r"\s*/\s*", cleaned)
    for part in parts:
        part = _LEADING_QTY_RE.sub("", part)
        frag = _clean_ingredient_fragment(part)
        if frag:
            ingredients.add(frag)

    if has_metformin and "metformin" not in ingredients:
        ingredients.add("metformin")

    return sorted(ingredients)


def normalize_drug_pair(
    code: str | None,
    description: str | None,
    lookup: dict[str, dict[str, object]] | None = None,
) -> DrugNormResult:
    """Normalize a single (CODE, DESCRIPTION) pair via Tier 1 lookup or Tier 2 fallback."""
    table = lookup if lookup is not None else load_rxnorm_lookup()
    code_trimmed = (code or "").strip()

    if code_trimmed in table:
        entry = table[code_trimmed]
        ingredients = list(entry["generic_ingredients"])  # type: ignore[arg-type]
        generic_name = str(entry["generic_name"])
        desc_text = (description or "").strip()
        if desc_text:
            desc_lower = desc_text.lower()
            desc_ingredients = normalize_description_regex(desc_text)
            tier1_terms = {ing.lower() for ing in ingredients if ing}
            tier1_primary = {ing.lower().split()[0] for ing in ingredients if ing.split()}
            has_overlap = (
                any(term in desc_lower for term in tier1_terms | tier1_primary)
                or bool(set(desc_ingredients) & tier1_terms)
            )
            if desc_ingredients and not has_overlap:
                return DrugNormResult(
                    code_trimmed=code_trimmed,
                    description=description,
                    generic_name=" + ".join(desc_ingredients),
                    generic_ingredients=desc_ingredients,
                    drug_norm_tier=TIER2_REGEX,
                    audit_rule_code=RULE_N_DRUG_CODE_DESC_MISMATCH,
                )
        if description and "metformin" in description.lower() and "metformin" not in ingredients:
            ingredients = sorted({*ingredients, "metformin"})
            generic_name = " + ".join(ingredients)
        return DrugNormResult(
            code_trimmed=code_trimmed,
            description=description,
            generic_name=generic_name,
            generic_ingredients=ingredients,
            drug_norm_tier=TIER1_RXNORM,
            audit_rule_code=None,
        )

    ingredients = normalize_description_regex(description)
    if ingredients:
        return DrugNormResult(
            code_trimmed=code_trimmed,
            description=description,
            generic_name=" + ".join(ingredients),
            generic_ingredients=ingredients,
            drug_norm_tier=TIER2_REGEX,
            audit_rule_code=RULE_N_DRUG_REGEX_FALLBACK,
        )

    return DrugNormResult(
        code_trimmed=code_trimmed,
        description=description,
        generic_name="unknown",
        generic_ingredients=[],
        drug_norm_tier=TIER_UNKNOWN,
        audit_rule_code=RULE_N_DRUG_UNKNOWN,
    )


def normalize_drug_pairs(
    pairs: list[tuple[str | None, str | None]],
) -> list[DrugNormResult]:
    """Normalize all distinct (CODE, DESCRIPTION) pairs."""
    lookup = load_rxnorm_lookup()
    return [normalize_drug_pair(code, desc, lookup=lookup) for code, desc in pairs]
