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
    "zero risk",
    "entirely benign",
    "no treatment needed",
    "no treatment is needed",
    "you have melanoma",
    "you have cancer",
    "diagnosed with",
)

# Specific treatments and survival statistics never belong in a screening
# note: the knowledge cards mention cryotherapy, Mohs surgery and 5-year
# survival, and a model copying them turns education into a treatment plan.
BANNED_CLINICAL_SPECIFICS = (
    "cryotherapy",
    "mohs",
    "5-fu",
    "fluorouracil",
    "imiquimod",
    "survival rate",
    "5-year survival",
    "five-year survival",
    "chemotherapy",
    "radiotherapy",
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


# Plain-language, validator-safe descriptions per class. Deliberately NOT
# the raw knowledge-card text: those cards say "harmless" / "zero risk" and
# name treatments, which must never reach a patient note.
SAFE_CARD_TEXT = {
    "nv": (
        "a common mole, a cluster of pigment-making cells that is usually "
        "non-cancerous",
        "Watch it for change in size, shape or colour, and have a "
        "dermatologist confirm it if it changes, itches or bleeds.",
    ),
    "mel": (
        "melanoma, a serious type of skin cancer that can spread if it is "
        "not caught early",
        "See a dermatologist as soon as possible for an in-person "
        "examination; do not wait to see whether it changes.",
    ),
    "bcc": (
        "basal cell carcinoma, a slow-growing skin cancer that rarely "
        "spreads far but keeps growing where it is",
        "Book a dermatologist promptly to confirm it and discuss removal.",
    ),
    "akiec": (
        "actinic keratosis, sun-damaged skin that can turn into skin "
        "cancer over time",
        "Have a dermatologist look at it within the next few weeks rather "
        "than only watching it.",
    ),
    "bkl": (
        "a seborrheic keratosis, a common warty growth that is usually "
        "non-cancerous",
        "It usually needs no treatment, but a dermatologist should confirm "
        "it if it catches, bleeds or changes.",
    ),
    "df": (
        "a dermatofibroma, a common firm bump under the skin that is "
        "usually non-cancerous",
        "These usually stay the same for years; a dermatologist should "
        "confirm it if it grows, hurts or changes.",
    ),
    "vasc": (
        "a blood-vessel spot such as a cherry angioma, usually "
        "non-cancerous",
        "A dermatologist should confirm it if it bleeds, grows quickly or "
        "looks different from your other spots.",
    ),
}

TIER_MEANING = {
    "green": "the result looks benign, so routine watching is the plan",
    "yellow": "it needs watching and a professional check, because the "
    "model is not certain enough to call it benign",
    "red": "the result needs prompt in-person attention",
}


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

    if has(BANNED_ABSOLUTES) or has(BANNED_CLINICAL_SPECIFICS):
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
        runner_up: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Generate a patient educational narrative that matches the displayed triage tier."""
        card = get_knowledge_card(prediction.top_class)

        if not self.client:
            return self._build_static_summary(
                prediction, card, patient_metadata, triage_zone, triage_label, runner_up
            )

        system_instruction = (
            "You write a short educational note about an AI skin-lesion screening result, "
            "for the person who took the photo. Reading level: plain everyday English, "
            "short sentences, no medical jargon without explaining it. "
            "The result comes from an automated model, not a doctor, and is not a diagnosis. "
            "STRUCTURE, exactly 3 sentences: "
            "Sentence 1: what the suggested lesion type is, in plain terms, phrased as "
            "'looks most like' -- never 'you have'. "
            "Sentence 2: what the displayed tier means and, when the result was a close "
            "call, say so honestly instead of sounding certain. "
            "Sentence 3: the one next step, with its timeframe. "
            "RULES: under 80 words total. No markdown, bullets, headers, asterisks or "
            "pipe characters. No preamble. Do not repeat percentages. Never name a "
            "specific treatment, medicine, surgery type or survival statistic. "
            "The displayed tier is authoritative: never upgrade or downgrade it, and "
            "never describe a yellow or red tier as low risk. Never claim certainty, "
            "never say a doctor visit is unnecessary, and never use the words harmless, "
            "safe, no danger, or zero risk. Always leave the reader knowing a "
            "dermatologist should confirm the result."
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
        plain_what, plain_next = SAFE_CARD_TEXT.get(
            prediction.top_class,
            ("a skin lesion the model could not describe in plain terms",
             "A dermatologist should examine it in person."),
        )
        confidence = prediction.calibrated_confidence
        certainty = (
            "the model is fairly confident"
            if confidence >= 0.85
            else "the model is moderately confident"
            if confidence >= 0.65
            else "the model is not very confident"
        )
        close_call = ""
        if runner_up and runner_up.get("probability") is not None:
            margin = confidence - float(runner_up["probability"])
            if margin < 0.25:
                close_call = (
                    f"- Close call: the second possibility was "
                    f"{runner_up.get('name') or runner_up.get('class_code')}, "
                    f"not far behind. Say the result was close.\n"
                )

        prompt = (
            f"Screening result facts:\n"
            f"- Suggested lesion type: {prediction.top_name} -- {plain_what}\n"
            f"- Displayed tier: {effective_zone} ({effective_label}), meaning "
            f"{TIER_MEANING.get(effective_zone, TIER_MEANING['yellow'])}\n"
            f"- Certainty: {certainty}\n"
            f"{close_call}"
            f"- Recommended next step: {plain_next}\n\n"
            f"{patient_section}"
            f"Write the 3-sentence note for the {effective_zone} tier."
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
            prediction, card, patient_metadata, effective_zone, effective_label, runner_up
        )

    def _build_static_summary(
        self,
        prediction: PredictionResult,
        card: dict,
        patient_metadata: Optional[Dict[str, Any]] = None,
        triage_zone: Optional[str] = None,
        triage_label: Optional[str] = None,
        runner_up: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Plain-language fallback in the same voice as the Groq note.

        Built only from SAFE_CARD_TEXT: the raw knowledge cards contain
        banned absolutes and treatment specifics, and the old fallback
        printed class-risk enums ("POTENTIALLY_MALIGNANT") at patients.
        """
        zone, label = resolve_triage(prediction, triage_zone, triage_label)
        plain_what, plain_next = SAFE_CARD_TEXT.get(
            prediction.top_class,
            ("a skin lesion the model could not describe in plain terms",
             "A dermatologist should examine it in person."),
        )
        site_str = ""
        if patient_metadata and patient_metadata.get("anatomical_site"):
            site_str = f" on the {patient_metadata['anatomical_site']}"
        close = ""
        if runner_up and runner_up.get("probability") is not None:
            if prediction.calibrated_confidence - float(runner_up["probability"]) < 0.25:
                close = (
                    f" It was a close call with "
                    f"{runner_up.get('name') or runner_up.get('class_code')}, "
                    f"so treat the label as uncertain."
                )
        urgency = ""
        if zone == "red" and not any(
            cue in plain_next.lower() for cue in URGENCY_CUES
        ):
            # A red routing tier on a usually-benign class still needs an
            # urgency cue; the class text alone may not carry one.
            urgency = " Please arrange this promptly."
        return (
            f"This photo looks most like {plain_what}{site_str}. "
            f"The {zone} tier ({label}) means "
            f"{TIER_MEANING.get(zone, TIER_MEANING['yellow'])}.{close} "
            f"{plain_next}{urgency} A dermatologist should confirm this; "
            f"AI screening is not a diagnosis."
        )
