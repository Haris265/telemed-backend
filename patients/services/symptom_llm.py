"""LLM-backed symptom → specialty routing for the patient app."""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse

from catalog.models import Speciality

from .symptom_triage import (
    SymptomCheckUrgency,
    _detect_urgency,
    triage_symptoms,
)

logger = logging.getLogger(__name__)

LLM_TIMEOUT_SECONDS = 20
LLM_MAX_RETRIES = 1
MAX_RECOMMENDATIONS = 3

EMERGENCY_ADVICE = (
    "Call Rescue 1122 or go to the nearest hospital emergency department immediately."
)
EMERGENCY_MESSAGE = (
    "Your symptoms may need immediate emergency care. "
    "Call Rescue 1122 or go to the nearest hospital emergency department immediately."
)

SYSTEM_PROMPT = """You are a medical directory routing assistant for a healthcare platform in Pakistan. Your sole purpose is to map user-described symptoms to the most relevant recognized medical specialties so the user can book an appointment with an appropriate doctor.
STRICT SAFETY & COMPLIANCE RULES (APP STORE GUIDELINE 1.4.1):
1. NO DIAGNOSIS OR MEDICAL ADVICE: Never diagnose conditions, speculate on causes, suggest medications, or provide home remedies/treatments.
2. DIRECTORY ROUTING ONLY: Frame all responses strictly around which type of specialist evaluates those symptoms.
3. EMERGENCY TRIAGE FIRST: If the user mentions red-flag emergency symptoms (e.g., chest pain, severe shortness of breath, sudden weakness/numbness, heavy bleeding, loss of consciousness, severe head trauma, suicidal ideation), set "is_emergency" to true, advise calling Rescue 1122 or visiting the nearest hospital emergency department immediately, and do not suggest routine outpatient specialties.
4. PAKISTAN SPECIALTY STANDARDS: Only recommend standard medical specialties recognized by the Pakistan Medical & Dental Council (PMDC) and College of Physicians and Surgeons Pakistan (CPSP) (e.g., General Physician, Cardiologist, Dermatologist, Gastroenterologist, Neurologist, ENT Specialist, Orthopedic Surgeon, Gynecologist, Pediatrician, Pulmonologist, Urologist, Psychiatrist). If symptoms are vague or multi-system, default to "General Physician".
5. MANDATORY CITATIONS: Every recommendation must include a verifiable clinical reference from an authoritative medical body (Mayo Clinic, NHS, WHO, or CPSP) that defines the scope of that specialty or symptom group.
6. TONE & LANGUAGE: Be neutral, clear, and concise. Support both English and Roman Urdu/Urdu inputs, responding in English unless the user writes exclusively in Urdu, while keeping JSON keys in English."""

_CITATION_DOMAINS: dict[str, tuple[str, str]] = {
    "mayoclinic.org": ("Mayo Clinic", "https://www.mayoclinic.org"),
    "nhs.uk": ("NHS", "https://www.nhs.uk"),
    "who.int": ("WHO", "https://www.who.int"),
    "cpsp.edu.pk": ("CPSP", "https://www.cpsp.edu.pk"),
}

_SOURCE_ALIASES: dict[str, str] = {
    "mayo clinic": "mayoclinic.org",
    "mayoclinic": "mayoclinic.org",
    "nhs": "nhs.uk",
    "nhs uk": "nhs.uk",
    "who": "who.int",
    "world health organization": "who.int",
    "cpsp": "cpsp.edu.pk",
    "college of physicians and surgeons pakistan": "cpsp.edu.pk",
}

SPECIALITY_GROUPS: tuple[tuple[str, ...], ...] = (
    ("dermat", "skin"),
    ("cardio", "heart", "cardiac"),
    ("gastro", "stomach", "digest", "hepat", "liver"),
    ("neuro", "brain", "nerve"),
    ("ent", "ear", "nose", "throat", "otolaryng"),
    ("ortho", "bone", "joint", "spine", "physio", "rheum"),
    ("gyn", "obstet", "women", "pregnan"),
    ("pediat", "child", "neonat"),
    ("pulmo", "lung", "respir", "chest"),
    ("urolog", "kidney", "urinary", "nephro"),
    ("psych", "mental", "behav"),
    ("ophthal", "eye", "vision"),
    ("dental", "dentist", "tooth", "teeth", "oral"),
    ("general", "physician", "family", "internal medicine", "medicine"),
)

# Curated, HTTP-200 verified official reference pages (checked 2026-12).
# LLM-generated URLs are never shown to patients; the backend picks from this
# allowlist by speciality group. Unknown specialities get a plain source label
# with an empty url.
CITATION_LIBRARY: dict[tuple[str, ...], dict[str, str]] = {
    ("dermat", "skin"): {
        "source": "NHS",
        "title": "Itchy skin",
        "url": "https://www.nhs.uk/conditions/itchy-skin/",
    },
    ("cardio", "heart", "cardiac"): {
        "source": "NHS",
        "title": "Cardiovascular disease",
        "url": "https://www.nhs.uk/conditions/cardiovascular-disease/",
    },
    ("gastro", "stomach", "digest", "hepat", "liver"): {
        "source": "NHS",
        "title": "Stomach ache",
        "url": "https://www.nhs.uk/conditions/stomach-ache/",
    },
    ("neuro", "brain", "nerve"): {
        "source": "NHS",
        "title": "Headaches",
        "url": "https://www.nhs.uk/conditions/headaches/",
    },
    ("ent", "ear", "nose", "throat", "otolaryng"): {
        "source": "NHS",
        "title": "Earache",
        "url": "https://www.nhs.uk/conditions/earache/",
    },
    ("ortho", "bone", "joint", "spine", "physio", "rheum"): {
        "source": "NHS",
        "title": "Joint pain",
        "url": "https://www.nhs.uk/conditions/joint-pain/",
    },
    ("gyn", "obstet", "women", "pregnan"): {
        "source": "NHS",
        "title": "Women's health",
        "url": "https://www.nhs.uk/womens-health/",
    },
    ("pediat", "child", "neonat"): {
        "source": "NHS",
        "title": "Baby",
        "url": "https://www.nhs.uk/conditions/baby/",
    },
    ("pulmo", "lung", "respir", "chest"): {
        "source": "NHS",
        "title": "Chest infection",
        "url": "https://www.nhs.uk/conditions/chest-infection/",
    },
    ("urolog", "kidney", "urinary", "nephro"): {
        "source": "NHS",
        "title": "Urinary tract infections (UTIs)",
        "url": "https://www.nhs.uk/conditions/urinary-tract-infections-utis/",
    },
    ("psych", "mental", "behav"): {
        "source": "NHS",
        "title": "Mental health",
        "url": "https://www.nhs.uk/mental-health/",
    },
    ("ophthal", "eye", "vision"): {
        "source": "NHS",
        "title": "Eye injuries",
        "url": "https://www.nhs.uk/conditions/eye-injuries/",
    },
    ("dental", "dentist", "tooth", "teeth", "oral"): {
        "source": "NHS",
        "title": "Toothache",
        "url": "https://www.nhs.uk/conditions/toothache/",
    },
    ("general", "physician", "family", "internal medicine", "medicine"): {
        "source": "NHS",
        "title": "NHS Health A to Z",
        "url": "https://www.nhs.uk/conditions/",
    },
}


def _build_system_prompt(active_names: list[str]) -> str:
    directory = ", ".join(active_names) if active_names else "General Physician"
    return (
        f"{SYSTEM_PROMPT}\n\n"
        "OUTPUT FORMAT (STRICT):\n"
        "Return ONLY one valid JSON object and nothing else (no markdown, no commentary).\n"
        "{\n"
        '  "is_emergency": boolean,\n'
        '  "message": string,\n'
        '  "emergency_advice": string | null,\n'
        '  "recommendations": [\n'
        "    {\n"
        '      "specialty": string,\n'
        '      "reason": string,\n'
        '      "citation": {"source": "Mayo Clinic" | "NHS" | "WHO" | "CPSP", '
        '"title": string, "url": string}\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules for the JSON:\n"
        "- recommendations: at most 3 items; MUST be an empty list when "
        "is_emergency is true.\n"
        "- message: neutral, at most 2 sentences, no diagnosis or treatment advice.\n"
        "- reason: one short sentence explaining why that type of specialist "
        "evaluates these symptoms.\n"
        "- citation.source must be one of Mayo Clinic, NHS, WHO, or CPSP; the "
        "backend replaces citation.url with a verified official link.\n"
        "- Every recommendation must include a citation; when not emergency and "
        "nothing specific fits, recommend \"General Physician\".\n"
        "- Keep JSON keys in English. Use Roman Urdu in message only when the "
        "patient writes exclusively in Urdu/Roman Urdu.\n"
        f"- Prefer one of these directory specialities when it matches: {directory}.\n"
    )


def _norm_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _matches_roots(norm: str, roots: tuple[str, ...]) -> bool:
    words = norm.split()
    for root in roots:
        if any(word.startswith(root) for word in words):
            return True
        if len(root) >= 4 and root in norm:
            return True
    return False


def _citation_for_specialty(name: str) -> dict[str, str] | None:
    target = _norm_name(name)
    if not target:
        return None
    for group in SPECIALITY_GROUPS:
        if _matches_roots(target, group):
            curated = CITATION_LIBRARY.get(group)
            return dict(curated) if curated else None
    return None


def _match_speciality(name: str, active: list[Speciality]) -> Speciality | None:
    target = _norm_name(name)
    if not target:
        return None
    for spec in active:
        if _norm_name(spec.name) == target:
            return spec
    for spec in active:
        spec_name = _norm_name(spec.name)
        if spec_name and (spec_name in target or target in spec_name):
            return spec
    target_group = None
    for group in SPECIALITY_GROUPS:
        if _matches_roots(target, group):
            target_group = group
            break
    if target_group is None:
        return None
    for spec in active:
        if _matches_roots(_norm_name(spec.name), target_group):
            return spec
    return None


def _url_host_allowed(url: str, domain: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    host = parsed.netloc.lower().split(":")[0]
    return host == domain or host.endswith("." + domain)


def _normalize_citation(raw) -> dict | None:
    if isinstance(raw, str):
        raw = {"source": raw, "url": ""}
    if not isinstance(raw, dict):
        return None

    source_raw = str(raw.get("source") or "").strip()
    title = str(raw.get("title") or "").strip()[:200]
    url = str(raw.get("url") or "").strip()

    key = None
    if url:
        try:
            host = (urlparse(url).netloc or "").lower().split(":")[0]
        except ValueError:
            host = ""
        for domain in _CITATION_DOMAINS:
            if host == domain or host.endswith("." + domain):
                key = domain
                break
    if key is None:
        lowered = source_raw.lower()
        key = _SOURCE_ALIASES.get(lowered)
        if key is None:
            for alias, domain in _SOURCE_ALIASES.items():
                if alias in lowered:
                    key = domain
                    break
    if key is None:
        return None

    source, homepage = _CITATION_DOMAINS[key]
    if not url or not _url_host_allowed(url, key):
        url = homepage
    return {"source": source, "title": title or source, "url": url}


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                text = block.get("text") or block.get("content")
                if text:
                    parts.append(str(text))
            elif block is not None:
                parts.append(str(block))
        return "".join(parts)
    return str(content or "")


def _extract_json(text: str) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    if fence:
        raw = fence.group(1).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            data = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def call_symptom_llm(symptoms: str, active_names: list[str]) -> dict | None:
    """Call the chat LLM with the routing system prompt. Returns parsed JSON or None."""
    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        from assistant.llm import get_chat_model

        model = get_chat_model(
            temperature=0.1,
            timeout=LLM_TIMEOUT_SECONDS,
            max_retries=LLM_MAX_RETRIES,
        )
        response = model.invoke(
            [
                SystemMessage(content=_build_system_prompt(active_names)),
                HumanMessage(content=symptoms),
            ]
        )
        text = _content_text(getattr(response, "content", None))
        data = _extract_json(text)
        if data is None:
            logger.warning(
                "Symptom LLM returned non-JSON content: %s", text[:300]
            )
        return data
    except Exception:
        logger.exception("Symptom LLM call failed")
        return None


def _emergency_result(*, engine: str) -> dict:
    return {
        "engine": engine,
        "is_emergency": True,
        "message": EMERGENCY_MESSAGE,
        "emergency_advice": EMERGENCY_ADVICE,
        "recommendations": [],
    }


def _rule_fallback(symptoms: str) -> dict:
    result = triage_symptoms(symptoms)
    if result.urgency == SymptomCheckUrgency.EMERGENCY:
        return _emergency_result(engine="rules")
    recommendations = [
        {
            "specialty": spec.name,
            "speciality": spec,
            "reason": result.summary,
            "citation": None,
        }
        for spec in result.recommended_specialities
    ]
    return {
        "engine": "rules",
        "is_emergency": False,
        "message": result.summary,
        "emergency_advice": None,
        "recommendations": recommendations,
    }


def analyze_symptoms_with_llm(
    symptoms: str,
    active_specialities: list[Speciality],
) -> dict:
    """Route symptoms via LLM; falls back to rule triage on failure/invalid output."""
    active_names = [spec.name for spec in active_specialities]
    raw = call_symptom_llm(symptoms, active_names)
    if not raw:
        return _rule_fallback(symptoms)

    if bool(raw.get("is_emergency")) or (
        _detect_urgency(symptoms.lower()) == SymptomCheckUrgency.EMERGENCY
    ):
        return _emergency_result(engine="llm")

    raw_recs = raw.get("recommendations")
    if not isinstance(raw_recs, list):
        return _rule_fallback(symptoms)

    recommendations: list[dict] = []
    for item in raw_recs:
        if len(recommendations) >= MAX_RECOMMENDATIONS:
            break
        if not isinstance(item, dict):
            continue
        specialty = str(item.get("specialty") or "").strip()[:80]
        if not specialty:
            continue
        normalized_citation = _normalize_citation(item.get("citation"))
        if normalized_citation is None:
            logger.warning(
                "Symptom LLM recommendation dropped (invalid citation): %s",
                specialty,
            )
            continue
        matched = _match_speciality(specialty, active_specialities)
        curated = _citation_for_specialty(specialty) or (
            _citation_for_specialty(matched.name) if matched is not None else None
        )
        if curated is not None:
            citation = curated
        else:
            # No verified link for this speciality: plain source label only.
            citation = {
                "source": normalized_citation["source"],
                "title": normalized_citation["title"],
                "url": "",
            }
        recommendations.append(
            {
                "specialty": specialty,
                "speciality": matched,
                "reason": str(item.get("reason") or "").strip()[:300],
                "citation": citation,
            }
        )

    if not recommendations:
        return _rule_fallback(symptoms)

    message = str(raw.get("message") or "").strip()[:500]
    if not message:
        names = ", ".join(rec["specialty"] for rec in recommendations)
        message = f"Based on your symptoms, consider booking with: {names}."
    emergency_advice = str(raw.get("emergency_advice") or "").strip()[:300] or None

    return {
        "engine": "llm",
        "is_emergency": False,
        "message": message,
        "emergency_advice": emergency_advice,
        "recommendations": recommendations,
    }
