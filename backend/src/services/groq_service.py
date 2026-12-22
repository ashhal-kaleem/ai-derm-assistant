"""Groq Clinical Advisory Service with Static Fallback.

The model assigns a class-level risk (BENIGN / POTENTIALLY_MALIGNANT /
MALIGNANT), but the tier the patient actually sees is the routing zone
(green / yellow / red), which also folds in confidence and abstention. Those
can disagree: a benign class at moderate confidence routes yellow. The note
must never read calmer than the badge, so the effective triage tier is passed
in explicitly and every generated note is checked against it before it is
returned. A note that fails the check is discarded and the static summary is
used instead.
"""

import logging
import os
from typing import Any, Dict, Optional
from src.domain.knowledge_cards import get_knowledge_card
from src.domain.models import PredictionResult

logger = logging.getLogger("dermassist.groq")

try:
    from groq import Groq
except ImportError:
    Groq = None

# Absolutes that read as reassurance. They are never acceptable in a triage
# note: the model is not a diagnosis and nothing here may promise safety.
BANNED_ABSOLUTES = (
    "harmless",
    "no danger",
    "not dangerous",
    "nothing to worry",
    "no need to worry",
    "no immediate danger",
    "completely safe",
    "totally safe",
    "you are safe",
    "definitely benign",
    "definitely not cancer",
    "cannot be cancer",
)

# A yellow or red tier must leave the patient with something to do.
FOLLOW_UP_CUES = (
    "dermatologist",
    "doctor",
    "physician",
    "clinician",
    "specialist",
    "appointment",
    "biopsy",
    "evaluation",
    "check",
    "monitor",
    "watch",
    "follow up",
    "follow-up",
)

# A red tier must carry urgency, not just a follow-up.
URGENCY_CUES = (
    "urgent",
    "as soon as possible",
    "right away",
    "promptly",
    "immediately",
    "soon",
)

MARKDOWN_MARKERS = ("*", "#", "|", "```")

# Models emit typographic dashes and quotes. "follow‑up" with U+2011 would not
# match the ASCII cue below and a safe yellow note would be thrown away for a
# formatting quirk, so the text is folded to ASCII before it is checked.
_UNICODE_FOLD = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
    }
)
MAX_CHARS = 600
MAX_WORDS = 90
MIN_CHARS = 40


ZONE_FOR_RISK = {
    "MALIGNANT": ("red", "See doctor urgently"),
    "POTENTIALLY_MALIGNANT": ("yellow", "Monitor"),
    "BENIGN": ("green", "Benign"),
}

ZONE_DEFAULT_LABEL = {
    "green": "Benign",
    "yellow": "Monitor",
    "red": "See doctor urgently",
}


def resolve_triage(
    prediction: PredictionResult,
    triage_zone: Optional[str],
    triage_label: Optional[str],
) -> tuple[str, str]:
    """Return the tier to show. Caller-supplied wins; otherwise derive from class risk.

    PredictionResult defaults routing_zone to "yellow", so falling back to it
    would label a melanoma as Monitor. The class-level risk is the safe default.
    """
    if triage_zone:
        zone = triage_zone.strip().lower()
        return zone, triage_label or ZONE_DEFAULT_LABEL.get(zone, "Monitor")
    risk_value = getattr(prediction.risk_level, "value", str(prediction.risk_level))
    zone, label = ZONE_FOR_RISK.get(risk_value.upper(), ("yellow", "Monitor"))
    return zone, label


def validate_summary(text: str, triage_zone: Optional[str] = None) -> bool:
    """True when a generated note is safe to show next to the assigned tier."""
    if not text:
        return False
    body = text.strip()
    if len(body) < MIN_CHARS or len(body) > MAX_CHARS:
        return False
    if len(body.split()) > MAX_WORDS:
        return False
    if any(marker in body for marker in MARKDOWN_MARKERS):
        return False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith(("- ", "• ", "* ")):
            return False
        # Numbered list items, e.g. "1. ..."
        if stripped[:3].rstrip(".").isdigit() and stripped[1:3] in (". ", ") "):
            return False

    lowered = body.translate(_UNICODE_FOLD).lower()
    # Models hyphenate freely: "no-danger" and "follow-up" have to match the
    # spaced phrases in the lists above.
    loose = lowered.replace("-", " ")

    def has(phrases) -> bool:
        return any(p in lowered or p in loose for p in phrases)

    if has(BANNED_ABSOLUTES):
        return False

    zone = (triage_zone or "").lower()
    if zone in ("yellow", "red") and not has(FOLLOW_UP_CUES):
        return False
    if zone == "red" and not has(URGENCY_CUES):
        return False
    return True


class GroqService:
    """Provides patient-friendly clinical educational summaries using Groq."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "openai/gpt-oss-120b",
        timeout: float = 8.0,
    ):
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.model = model
        self.client = None
        if self.api_key and Groq is not None:
            try:
                # Bounded wait and no SDK retries: on any failure the static summary is used.
                self.client = Groq(api_key=self.api_key, timeout=timeout, max_retries=0)
            except Exception:
                self.client = None

    def __repr__(self) -> str:
        return f"<GroqService model='{self.model}' active={self.client is not None}>"

    def __str__(self) -> str:
        return self.__repr__()

    def generate_clinical_summary(
        self,
        prediction: PredictionResult,
        patient_metadata: Optional[Dict[str, Any]] = None,
        triage_zone: Optional[str] = None,
        triage_label: Optional[str] = None,
    ) -> str:
        """Generate a patient educational narrative that matches the displayed triage tier."""
        card = get_knowledge_card(prediction.top_class)

        if not self.client:
            return self._build_static_summary(
                prediction, card, patient_metadata, triage_zone, triage_label
            )

        system_instruction = (
            "You write short, plain-language educational notes about an AI skin-lesion triage result for a patient. "
            "The result comes from an automated model, not a doctor, and is not a diagnosis. "
            "RULES: "
            "1. Strictly 2 to 3 sentences total (under 75 words). "
            "2. NEVER use markdown tables, bullet points, headers, asterisks, or pipe characters. "
            "3. No conversational preamble. "
            "4. Cover: 1) What the suggested lesion type is in plain terms, 2) What the displayed triage tier means, and 3) The recommended next step. "
            "5. The triage tier given to you is authoritative. Never upgrade or downgrade it, and never describe a non-green tier as low risk. "
            "6. Never claim certainty and never tell the patient a doctor visit is unnecessary; always say a dermatologist should confirm. "
            "7. Never use the words harmless, safe, or no danger."
        )

        patient_section = ""
        if patient_metadata:
            meta_items = []
            if patient_metadata.get("age") is not None:
                meta_items.append(f"- Reported Patient Age: {patient_metadata['age']} years")
            if patient_metadata.get("sex"):
                meta_items.append(f"- Reported Biological Sex: {str(patient_metadata['sex']).title()}")
            if patient_metadata.get("anatomical_site"):
                meta_items.append(f"- Reported Anatomical Site: {patient_metadata['anatomical_site']}")
            if patient_metadata.get("history_of_melanoma") is not None:
                hist_str = "Yes (Personal or familial history)" if patient_metadata["history_of_melanoma"] else "No prior history"
                meta_items.append(f"- History of Melanoma: {hist_str}")

            if meta_items:
                patient_section = (
                    "Patient-Reported Context (Self-Reported, Independent of Image Analysis):\n"
                    + "\n".join(meta_items)
                    + "\n\n"
                )

        effective_zone, effective_label = resolve_triage(prediction, triage_zone, triage_label)

        prompt = (
            f"Model Algorithmic Assessment:\n"
            f"- Clinical Classification: {prediction.top_name} ({prediction.top_class})\n"
            f"- Displayed Triage Tier: {effective_zone} ({effective_label})\n"
            f"- Class-Level Risk: {prediction.risk_level.value}\n"
            f"- Calibrated Confidence: {prediction.calibrated_confidence * 100:.1f}%\n"
            f"- Clinical Ground Truth: {card['description']}\n"
            f"- Recommended Action: {card['urgency']}\n\n"
            f"{patient_section}"
            f"Write the concise 2-to-3 sentence clinical note for the {effective_zone} tier."
        )

        # gpt-oss-20b has its own free-tier quota, so it backs up the main model.
        fallback_models = [m for m in ["openai/gpt-oss-20b"] if m != self.model]
        for model_name in [self.model] + fallback_models:
            try:
                chat_completion = self.client.chat.completions.create(
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": prompt}
                    ],
                    model=model_name,
                    temperature=0.1,
                    # Reasoning models: keep thinking short and hidden to save tokens.
                    reasoning_effort="low",
                    include_reasoning=False,
                    max_completion_tokens=400,
                )
                content = chat_completion.choices[0].message.content
                if content and validate_summary(content, effective_zone):
                    return content.strip()
                if content:
                    logger.warning(
                        f"Groq model {model_name} returned a note that failed triage validation "
                        f"for zone {effective_zone}; discarding it"
                    )
            except Exception as exc:
                logger.warning(f"Groq model {model_name} failed: {type(exc).__name__}")
                continue
        return self._build_static_summary(
            prediction, card, patient_metadata, effective_zone, effective_label
        )

    def _build_static_summary(
        self,
        prediction: PredictionResult,
        card: dict,
        patient_metadata: Optional[Dict[str, Any]] = None,
        triage_zone: Optional[str] = None,
        triage_label: Optional[str] = None,
    ) -> str:
        """Concise physician-grade fallback narrative built from static clinical knowledge cards."""
        site_str = ""
        if patient_metadata and patient_metadata.get("anatomical_site"):
            site_str = f" on the {patient_metadata['anatomical_site']}"
        zone, label = resolve_triage(prediction, triage_zone, triage_label)
        return (
            f"Clinical impression is consistent with {card['common_name']}{site_str}. "
            f"Triage tier: {zone} ({label}) at {prediction.calibrated_confidence * 100:.1f}% calibrated confidence, "
            f"class-level risk {prediction.risk_level.value}. "
            f"{card['description'].split('.')[0]}. "
            f"{card['urgency']} A dermatologist should confirm this result."
        )
