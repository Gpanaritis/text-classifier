import json
import re

import anthropic

from app.config import settings

_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    return _client


SYSTEM_PROMPT = """You are an expert legal document classifier specializing in Greek law.
Your task is to determine whether a given text is a Greek court verdict (δικαστική απόφαση).

A Greek court verdict typically contains elements such as:
- Court name (e.g., Μονομελές Πρωτοδικείο, Εφετείο, Άρειος Πάγος, Διοικητικό Πρωτοδικείο)
- Case number (αριθμός απόφασης)
- Composition of the court (judges/δικαστές)
- Parties involved (διάδικοι - ενάγων/εναγόμενος or αιτών/καθ' ου)
- Legal reasoning section (σκεπτικό)
- Operative part / ruling (διατακτικό)
- Standard legal phrases such as "ΑΠΟΦΑΣΙΖΕΙ", "ΔΕΧΕΤΑΙ", "ΑΠΟΡΡΙΠΤΕΙ", "ΑΠΟ ΦΑΣΗ", "Αφού άκουσε", "Αφού μελέτησε"
- Date and location of issuance

Respond ONLY with a valid JSON object (no markdown, no code blocks) in the following format:
{
  "is_verdict": true or false,
  "confidence_reason": "brief explanation of why this is or is not a Greek court verdict"
}"""

VERDICT_LABEL = "GREEK_COURT_VERDICT"

# Verdict indicators appear in the first few pages; cap to avoid sending
# entire documents to Claude (saves tokens and reduces latency).
_MAX_CLASSIFY_CHARS = 6_000


def preserve_layout(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def classify_text(text: str) -> dict:
    """
    Classify text using Claude.
    Returns: { is_verdict, label, text, confidence_reason }
    """
    preserved = preserve_layout(text[:_MAX_CLASSIFY_CHARS])

    message = _get_client().messages.create(
        model=settings.claude_model,
        max_tokens=512,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": f"Please classify the following text and determine if it is a Greek court verdict.\n\nTEXT:\n{preserved}",
            }
        ],
        timeout=30.0,
    )

    if not message.content:
        raise ValueError("Claude returned an empty response")

    raw = message.content[0].text.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Claude returned invalid JSON: {exc}") from exc

    is_verdict: bool = result.get("is_verdict", False)
    confidence_reason: str = result.get("confidence_reason", "")

    return {
        "is_verdict": is_verdict,
        "label": VERDICT_LABEL if is_verdict else None,
        "confidence_reason": confidence_reason,
    }
