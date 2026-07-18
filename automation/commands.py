from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AutomationCommand:
    command: str
    provider: str
    prompt: str | None = None
    requiresApproval: bool = True
    providers: list[str] | None = None
    sessionId: str | None = None
    promptNodeId: str | None = None
    browserMode: str | None = None

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> "AutomationCommand":
        return cls(
            command=str(payload.get("command", "")),
            provider=str(payload.get("provider", "")),
            prompt=payload.get("prompt"),
            requiresApproval=bool(payload.get("requiresApproval", True)),
            providers=payload.get("providers"),
            sessionId=payload.get("sessionId"),
            promptNodeId=payload.get("promptNodeId"),
            browserMode=payload.get("browserMode"),
        )


def result(
    *,
    ok: bool,
    provider: str,
    status: str,
    text: str | None = None,
    reason: str | None = None,
    capture_method: str | None = None,
    prompt_echo_verified: bool | None = None,
    new_turn_verified: bool | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": ok,
        "provider": provider,
        "status": status,
    }
    if text is not None:
        payload["text"] = text
    if reason is not None:
        payload["reason"] = reason
    if capture_method is not None:
        payload["captureMethod"] = capture_method
    if prompt_echo_verified is not None:
        payload["promptEchoVerified"] = prompt_echo_verified
    if new_turn_verified is not None:
        payload["newTurnVerified"] = new_turn_verified
    if error is not None:
        payload["error"] = error
    return payload
