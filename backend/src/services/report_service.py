import base64
import io
import html
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from PIL import Image

from src.domain.models import CLASS_NAMES, CLASS_PLAIN

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


class ReportService:
    """Generates the patient screening-report PDF using ReportLab."""

    def __init__(self):
        self.styles = getSampleStyleSheet()
        self._init_custom_styles()

    def _init_custom_styles(self):
        self.title_style = ParagraphStyle(
            "DocTitle",
            parent=self.styles["Heading1"],
            fontSize=20,
            leading=24,
            textColor=colors.HexColor("#111111"),
            spaceAfter=4,
        )
        self.subtitle_style = ParagraphStyle(
            "DocSubtitle",
            parent=self.styles["Normal"],
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#6B6557"),
        )
        self.heading_style = ParagraphStyle(
            "SectionHeading",
            parent=self.styles["Heading2"],
            fontSize=13,
            leading=16,
            textColor=colors.HexColor("#111111"),
            spaceBefore=8,
            spaceAfter=4,
        )
        self.body_style = ParagraphStyle(
            "Body",
            parent=self.styles["BodyText"],
            fontSize=9.5,
            leading=14,
            textColor=colors.HexColor("#2A271F"),
        )
        self.disclaimer_style = ParagraphStyle(
            "Disclaimer",
            parent=self.styles["Normal"],
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#6B6557"),
            alignment=1,  # Center
        )

    def _prepare_image_flowable(self, image_data: Any, max_size: int = 180) -> Optional[RLImage]:
        """Convert base64 string, PIL image, or bytes into an aspect-ratio preserved ReportLab Image."""
        if not image_data:
            return None
        try:
            buf = io.BytesIO()
            if isinstance(image_data, str):
                if "," in image_data:
                    image_data = image_data.split(",", 1)[1]
                raw_bytes = base64.b64decode(image_data)
                pil_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
            elif isinstance(image_data, bytes):
                pil_img = Image.open(io.BytesIO(image_data)).convert("RGB")
            elif isinstance(image_data, Image.Image):
                pil_img = image_data.convert("RGB")
            else:
                return None

            pil_img.thumbnail((max_size, max_size))
            pil_img.save(buf, format="JPEG", quality=85)
            buf.seek(0)
            # Fit inside a 2.9in box without distorting: a photograph squashed to
            # a square is not the photograph the patient submitted.
            width, height = pil_img.size
            scale = (2.9 * inch) / max(width, height)
            return RLImage(buf, width=width * scale, height=height * scale)
        except Exception:
            return None

    def generate_pdf(
        self,
        prediction: Dict[str, Any],
        history: Optional[List[Dict[str, Any]]] = None,
        original_image_b64: Optional[str] = None,
        heatmap_b64: Optional[str] = None,
    ) -> bytes:
        """Render the screening report PDF into an in-memory buffer."""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            title="DermAssist AI — Skin Screening Report",
            author="DermAssist AI",
            rightMargin=36,
            leftMargin=36,
            topMargin=36,
            bottomMargin=36,
        )
        story = []

        # 1. Header. Screening language throughout: this is not a
        # diagnostic report and must not read like one.
        date_str = datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC")
        story.append(Paragraph("DermAssist AI — Skin Screening Report", self.title_style))
        meta_bits = [f"Generated {date_str}", "Educational screening, not a diagnosis"]
        model_version = str(prediction.get("model_version") or "").strip()
        if model_version:
            # Which model actually served this scan (e.g. compact
            # single-member vs full ensemble) belongs on the report a
            # clinician reads, not only in /health.
            meta_bits.append(f"Model: {html.escape(model_version)}")
        if prediction.get("scan_id"):
            meta_bits.append(f"Scan ID: {html.escape(str(prediction['scan_id']))}")
        story.append(Paragraph(" &nbsp;|&nbsp; ".join(meta_bits), self.subtitle_style))
        context = prediction.get("patient_context") or {}
        if isinstance(context, dict) and context:
            labels = {
                "age": "Age",
                "sex": "Sex",
                "site": "Site",
                "anatomical_site": "Site",
                "family_history": "Family history of melanoma",
                "familyHistory": "Family history of melanoma",
            }
            shown = []
            for key, label in labels.items():
                value = context.get(key)
                if value is None or value == "" or label in [s.split(":")[0] for s in shown]:
                    continue
                if isinstance(value, bool):
                    value = "Yes" if value else "No"
                shown.append(f"{label}: {html.escape(str(value))}")
            if shown:
                story.append(Paragraph(
                    "Self-reported context — " + " &nbsp;·&nbsp; ".join(shown),
                    self.subtitle_style,
                ))
        story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#111111"), spaceAfter=10, spaceBefore=4))

        # 2. Key Findings Summary Table
        is_abstained = prediction.get("is_actionable") is False
        raw_class_name = prediction.get("class_name") or "Skin Lesion"
        class_name = "Inconclusive (no lesion type assigned)" if is_abstained else raw_class_name
        class_code = (prediction.get("predicted_class") or "unk").upper()
        conf = float(prediction.get("confidence") or 0.0)
        risk_level = str(prediction.get("risk_level") or "green").lower()
        risk_label = prediction.get("risk_label") or ("See doctor urgently" if risk_level == "red" else ("Monitor" if risk_level == "yellow" else "Benign"))
        # The report must never reassure more than the prediction does. An
        # abstention, or a prediction carrying no confidence at all, is never
        # printed as benign and never as low uncertainty.
        if is_abstained or conf <= 0.0:
            if risk_level == "green":
                risk_level = "yellow"
            if str(risk_label).strip().lower() == "benign":
                risk_label = "Monitor"
        uncertainty_text = (
            "High"
            if is_abstained or conf <= 0.0
            else str(prediction.get("uncertainty") or "Low").capitalize()
        )

        tier_colors = {"red": "#A33A2F", "yellow": "#B8873B", "green": "#4B7F52"}
        tier_tints = {"red": "#F7E8E4", "yellow": "#F6EEDD", "green": "#E7EFE4"}
        badge_color = tier_colors.get(risk_level, tier_colors["yellow"])
        safe_class_name = html.escape(str(class_name))
        safe_class_code = html.escape(str(class_code))
        safe_risk_label = html.escape(str(risk_label).upper())
        safe_uncertainty = html.escape(uncertainty_text)
        plain_name = CLASS_PLAIN.get(str(prediction.get("predicted_class") or "").lower())
        heading = (
            "Inconclusive"
            if is_abstained
            else {"green": "Looks benign", "yellow": "Keep an eye on it",
                  "red": "See a doctor soon"}.get(risk_level, "Keep an eye on it")
        )
        if is_abstained:
            verdict_line = "No lesion type was assigned from this photo."
            detail_line = (
                f"Tier: <b>{safe_risk_label}</b> &nbsp;·&nbsp; "
                f"Uncertainty: <b>{safe_uncertainty}</b>. Retake the photo in "
                f"focus with the lesion filling the frame, and have any "
                f"persistent or changing lesion examined in person."
            )
        else:
            shown_name = plain_name or class_name
            verdict_line = (
                f"Most likely: <b>{html.escape(str(shown_name))}</b> "
                f"({safe_class_code})"
                + (f" — {safe_class_name}" if plain_name and plain_name.lower() not in str(class_name).lower() else "")
            )
            detail_line = (
                f"Tier: <b>{safe_risk_label}</b> &nbsp;·&nbsp; "
                f"Model confidence: <b>{conf * 100:.1f}%</b> "
                f"(calibrated; confidence in the label, not the chance of disease) "
                f"&nbsp;·&nbsp; Uncertainty: <b>{safe_uncertainty}</b>"
            )
            # Close call, stated on the report just as on the result page.
            probs_for_margin = prediction.get("probabilities") or []
            ranked = sorted(
                (
                    (str(p.get("class_code") or "").lower(), float(p.get("probability") or 0.0))
                    for p in probs_for_margin
                    if isinstance(p, dict)
                ),
                key=lambda r: r[1],
                reverse=True,
            )
            if len(ranked) > 1 and conf - ranked[1][1] < 0.25:
                runner = CLASS_PLAIN.get(ranked[1][0], ranked[1][0].upper())
                detail_line += (
                    f"<br/>Close call: {html.escape(runner)} was second at "
                    f"{ranked[1][1] * 100:.0f}%, so treat the label as uncertain."
                )
        verdict_table = Table(
            [[
                Paragraph(
                    f"<font size=15><b>{html.escape(heading)}</b></font><br/>"
                    f"{verdict_line}<br/>{detail_line}",
                    self.body_style,
                )
            ]],
            colWidths=[7.5 * inch],
        )
        verdict_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(tier_tints.get(risk_level, tier_tints["yellow"]))),
            ("LINEBELOW", (0, 0), (-1, 0), 3, colors.HexColor(badge_color)),
            ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#D9D2C4")),
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ("LEFTPADDING", (0, 0), (-1, -1), 12),
            ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ]))
        story.append(verdict_table)
        story.append(Spacer(1, 10))

        # 2b. Full class probability breakdown, for the clinician reading this
        # report. Never printed for an abstention: the model named no class, so
        # listing classes would contradict "Inconclusive" above.
        if not is_abstained:
            probs = prediction.get("probabilities") or []
            rows = []
            if isinstance(probs, list) and probs:
                for item in probs:
                    try:
                        code = str(item.get("class_code") or "").lower()
                        prob = float(item.get("probability") or 0.0)
                    except (AttributeError, TypeError, ValueError):
                        continue
                    rows.append((code, prob))
            else:
                for code, prob in zip(CLASS_NAMES, prediction.get("all_probs") or []):
                    try:
                        rows.append((code, float(prob)))
                    except (TypeError, ValueError):
                        continue
            if rows:
                rows.sort(key=lambda r: r[1], reverse=True)
                story.append(Paragraph("Class Probability Breakdown", self.heading_style))
                story.append(Paragraph(
                    "Model output, printed for clinician reference. These are the model's "
                    "calibrated class probabilities, not the probability of disease.",
                    self.subtitle_style,
                ))
                table_rows = [["Class", "Code", "", "Probability"]]
                for code, prob in rows:
                    # Proportional bar so the split reads at a glance; the
                    # number beside it stays the exact calibrated value.
                    bar_width = max(0.02, min(1.0, prob)) * 1.9 * inch
                    bar = Table([[""]], colWidths=[bar_width], rowHeights=[7])
                    bar.setStyle(TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#8C7B62")),
                        ("TOPPADDING", (0, 0), (-1, -1), 0),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ]))
                    table_rows.append([
                        CLASS_PLAIN.get(code, code.upper() or "Unknown"),
                        (code or "unk").upper(),
                        bar,
                        f"{prob * 100:.1f}%",
                    ])
                prob_table = Table(table_rows, colWidths=[2.4 * inch, 0.9 * inch, 2.1 * inch, 1.1 * inch])
                prob_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EFE9DC")),
                    ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#D9D2C4")),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E7E2D8")),
                    ("ALIGN", (3, 1), (3, -1), "RIGHT"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(prob_table)
                story.append(Paragraph(
                    "This is the model's confidence, not the chance of disease.",
                    self.subtitle_style,
                ))
                story.append(Spacer(1, 10))

        # 3. Visual Evidence (Photo + analytical CAM heatmap side-by-side)
        orig_img_flow = self._prepare_image_flowable(original_image_b64 or prediction.get("image_b64"))
        heat_img_flow = self._prepare_image_flowable(heatmap_b64 or prediction.get("heatmap_b64"))

        if orig_img_flow or heat_img_flow:
            story.append(Paragraph("Photo and heatmap", self.heading_style))
            img_row = []
            img_labels = []
            if orig_img_flow:
                img_row.append(orig_img_flow)
                img_labels.append(Paragraph("<b>Your photo</b>", self.body_style))
            if heat_img_flow:
                img_row.append(heat_img_flow)
                img_labels.append(Paragraph("<b>Where the AI looked</b> (warmer = more influence on the label)", self.body_style))

            if img_row:
                img_table = Table([img_row, img_labels], colWidths=[3.5 * inch] * len(img_row))
                img_table.setStyle(TableStyle([
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(img_table)
                story.append(Paragraph(
                    "The heatmap is occlusion sensitivity: parts of the photo were "
                    "covered in turn and the change in the model's answer was "
                    "measured. It shows what influenced the label, not where "
                    "disease is, and it is not evidence for or against any "
                    "diagnosis.",
                    self.subtitle_style,
                ))
                story.append(Spacer(1, 8))

        # 4. Plain-language summary (Groq, validated) + next steps that
        # print whether or not the summary exists.
        explanation = prediction.get("llm_explanation")
        if explanation:
            story.append(Paragraph("Plain-language summary", self.heading_style))
            # Safely format markdown for ReportLab Paragraph XML parser
            clean_text = html.escape(explanation)
            clean_text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", clean_text)
            clean_text = re.sub(r"^#{1,6}\s*(.+?)$", r"<b>\1</b>", clean_text, flags=re.M)
            clean_text = re.sub(r"`(.+?)`", r"<i>\1</i>", clean_text)
            clean_text = clean_text.replace("\n\n", "<br/><br/>").replace("\n", "<br/>")
            story.append(Paragraph(clean_text, self.body_style))
            story.append(Spacer(1, 8))

        story.append(Paragraph("What to do next", self.heading_style))
        next_step = {
            "green": "Watch the spot for change in size, shape or colour. "
                     "Routine watching is reasonable, but any change, bleeding, "
                     "itching or new pain means getting it checked in person.",
            "yellow": "Watch it closely and book a professional check. This tier "
                      "means the model is not certain enough to call the lesion "
                      "benign, so an in-person examination is the deciding step.",
            "red": "Book a dermatologist as soon as you can and take this report "
                   "with you. Do not wait to see whether the spot changes first.",
        }.get(risk_level, "Have the lesion examined in person by a dermatologist.")
        story.append(Paragraph(next_step, self.body_style))
        story.append(Paragraph(
            "Whatever the tier: a spot that grows, changes colour, bleeds, crusts, "
            "itches persistently or does not heal within a few weeks should be "
            "examined in person. If you are worried, that worry alone is reason "
            "enough to be seen.",
            self.body_style,
        ))
        story.append(Spacer(1, 8))

        # 5. Longitudinal Visit History Table (if provided)
        if history and len(history) > 0:
            story.append(Paragraph("Longitudinal Visit History", self.heading_style))
            hist_rows = [["Visit Date", "Suggested Class", "Confidence", "Risk"]]
            for h in history[:5]:
                hist_date = h.get("date", "")[:10]
                hist_cls = h.get("class_name") or h.get("predicted_class", "—")
                hist_conf = f"{float(h.get('confidence', 0)) * 100:.1f}%"
                hist_risk = str(h.get("risk_level", "green")).upper()
                hist_rows.append([hist_date, hist_cls, hist_conf, hist_risk])

            hist_table = Table(hist_rows, colWidths=[1.8 * inch, 2.5 * inch, 1.5 * inch, 1.4 * inch])
            hist_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111111")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#B0BEC5")),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(hist_table)
            story.append(Spacer(1, 10))

        # 6. Non-Removable Legal Disclaimer Footer
        story.append(Spacer(1, 12))
        story.append(HRFlowable(width="100%", thickness=0.8, color=colors.HexColor("#CFD8DC"), spaceAfter=6))
        story.append(Paragraph(
            "<b>MANDATORY MEDICAL DISCLAIMER:</b> This report is generated by an artificial intelligence assistant for educational and triage pre-screening purposes only. "
            "It does NOT constitute a formal medical diagnosis or treatment recommendation. Always bring this report to a licensed dermatologist for clinical verification.",
            self.disclaimer_style,
        ))

        def _footer(canvas, doc_):
            canvas.saveState()
            canvas.setFont("Helvetica", 7.5)
            canvas.setFillColor(colors.HexColor("#6B6557"))
            canvas.drawString(
                36, 22,
                "DermAssist AI screening report — educational only, not a diagnosis. "
                "A dermatologist should confirm every result.",
            )
            canvas.drawRightString(letter[0] - 36, 22, f"Page {doc_.page}")
            canvas.restoreState()

        doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
        pdf_bytes = buffer.getvalue()
        buffer.close()
        return pdf_bytes

    def generate_pdf_base64(
        self,
        prediction: Dict[str, Any],
        history: Optional[List[Dict[str, Any]]] = None,
        original_image_b64: Optional[str] = None,
        heatmap_b64: Optional[str] = None,
    ) -> str:
        """Return base64-encoded PDF string."""
        pdf_bytes = self.generate_pdf(prediction, history, original_image_b64, heatmap_b64)
        return base64.b64encode(pdf_bytes).decode("utf-8")
