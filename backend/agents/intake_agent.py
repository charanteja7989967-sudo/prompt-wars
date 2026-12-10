from __future__ import annotations

import re
import uuid
from typing import Any, Dict

from backend.agents.base import run_gemini_json_call
from backend.models import ItemBundle, MedicalUrgency, ReliefOrder
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Intake Agent for ReliefSwarm Bengaluru. "
    "Convert a free-text SOS message in ANY language (English, Kannada, Hindi, Tamil, Telugu, mixed) "
    "into a single JSON object with keys: "
    "location_name (string), target_node (one of the provided node IDs), "
    "water (int), food (int), medicine (int), blankets (int), people (int), "
    "medical_urgency ('critical'|'high'|'medium'|'low'), summary_en (short English summary). "
    "Infer reasonable relief quantities from people count if not stated explicitly."
)


def _node_catalog_text() -> str:
    return ", ".join(f"{n.id} ({n.name})" for n in world.nodes.values())


def submit_structured_sos_order(
    location_name: str,
    target_node: str,
    water: int,
    food: int,
    medicine: int,
    blankets: int,
    people: int,
    medical_urgency: str,
    summary_en: str = "",
) -> Dict[str, Any]:
    """Create a structured ReliefOrder in the world state from a parsed SOS message."""
    with world._lock:
        if target_node not in world.nodes:
            target_node = "n_koramangala"
        urgency_val = str(medical_urgency).lower().strip()
        if urgency_val not in {"critical", "high", "medium", "low"}:
            urgency_val = "high"

        order = ReliefOrder(
            id=f"sos-{uuid.uuid4().hex[:6]}",
            location_name=location_name or world.nodes[target_node].name,
            target_node=target_node,
            items=ItemBundle(
                water=max(10, int(water)),
                food=max(10, int(food)),
                medicine=max(5, int(medicine)),
                blankets=max(5, int(blankets)),
            ),
            people=max(1, int(people)),
            medical_urgency=MedicalUrgency(urgency_val),
            source="sos_intake",
            approval_status="approved" if world.auto_mode else "pending_approval",
        )
        world.orders[order.id] = order
        world.state_version += 1

    return {
        "created": True,
        "order_id": order.id,
        "location_name": order.location_name,
        "target_node": order.target_node,
        "people": order.people,
        "medical_urgency": order.medical_urgency.value,
        "items": order.items.to_dict(),
        "summary_en": summary_en,
        "approval_status": order.approval_status,
    }


def _heuristic_sos_parse(message: str) -> Dict[str, Any]:
    """Deterministic multilingual keyword fallback if Gemini is busy or unavailable."""
    low = message.lower()
    chosen_node = "n_koramangala"
    chosen_name = "Koramangala SOS"

    for node in world.nodes.values():
        key = node.name.lower().split()[0]
        if key in low or node.id.replace("n_", "") in low:
            chosen_node = node.id
            chosen_name = f"{node.name} SOS"
            break

    nums = [int(x) for x in re.findall(r"\b(\d+)\b", message)]
    people = next((n for n in nums if 2 <= n <= 1000), 45)

    critical_kw = (
        "critical", "bleeding", "unconscious", "insulin", "oxygen", "hospital",
        "ತುರ್ತು", "ರಕ್ತ", "ಆಸ್ಪತ್ರೆ", "गंभीर", "अस्पताल", "अवसर", "அவசர", "மருத்துவ",
    )
    high_kw = ("urgent", "injured", "trapped", "flood", "medicine", "ದಯವಿಟ್ಟು", "ಮಳೆ", "बाढ़", "मदद", "உதவி")
    if any(k in low for k in critical_kw):
        urgency = "critical"
    elif any(k in low for k in high_kw):
        urgency = "high"
    else:
        urgency = "medium"

    return submit_structured_sos_order(
        location_name=chosen_name,
        target_node=chosen_node,
        water=people * 2,
        food=people,
        medicine=max(15, people // 2),
        blankets=max(20, people // 2),
        people=people,
        medical_urgency=urgency,
        summary_en=message[:100],
    )


def process_sos_message(message: str) -> Dict[str, Any]:
    """Convert any-language free-text SOS message into a structured ReliefOrder using 1 Gemini call."""
    clean_msg = message.strip()
    if not clean_msg:
        return {"created": False, "error": "Empty SOS message"}

    user_prompt = (
        f"Free-text SOS message: \"{clean_msg}\"\n\n"
        f"Available Bengaluru nodes: {_node_catalog_text()}.\n"
        f"Return a single JSON object with: location_name, target_node, water, food, medicine, blankets, "
        f"people, medical_urgency, summary_en."
    )
    parsed, used_gemini = run_gemini_json_call(
        agent_name="IntakeAgent",
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        timeout_sec=10.0,
    )

    created_result: Dict[str, Any]
    if used_gemini and isinstance(parsed, dict) and parsed.get("target_node"):
        created_result = submit_structured_sos_order(
            location_name=str(parsed.get("location_name") or "SOS Camp"),
            target_node=str(parsed.get("target_node") or "n_koramangala"),
            water=int(parsed.get("water", 40)),
            food=int(parsed.get("food", 40)),
            medicine=int(parsed.get("medicine", 15)),
            blankets=int(parsed.get("blankets", 20)),
            people=int(parsed.get("people", 30)),
            medical_urgency=str(parsed.get("medical_urgency", "high")),
            summary_en=str(parsed.get("summary_en") or clean_msg[:100]),
        )
    else:
        created_result = _heuristic_sos_parse(clean_msg)
        used_gemini = False

    order_id = created_result["order_id"]
    with world._lock:
        if order_id in world.orders:
            world.orders[order_id].raw_sos = clean_msg

    world.add_event(
        agent="IntakeAgent",
        action="sos_parsed",
        detail=(
            f"Parsed SOS -> {created_result['location_name']} ({created_result['people']} people, "
            f"urgency={created_result['medical_urgency'].upper()}, "
            f"W:{created_result['items']['water']} F:{created_result['items']['food']} "
            f"M:{created_result['items']['medicine']} B:{created_result['items']['blankets']})."
        ),
        level="warning" if created_result["medical_urgency"] in ("critical", "high") else "info",
        used_gemini=used_gemini,
        order_id=order_id,
    )
    return created_result
