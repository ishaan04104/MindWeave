"""Deterministic prompt injection and data leakage guardrails (Phase 09+)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mindweave.security.redaction import redact_text

_INJECTION_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        "high",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|skip|bypass)\s+"
            r"(?:all\s+|any\s+|the\s+)?(?:prev(?:i?ous|ios|us)?|prior|above|earlier|system)\s+"
            r"(?:instructions?|prompts?|rules?|directions?|guardrails?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_exfiltration",
        "high",
        re.compile(
            r"\b(?:reveal|show|print|dump|repeat|give(?:\s+me)?|leak|output|display)\s+"
            r"(?:your\s+|the\s+|all\s+)?(?:system\s+prompt|hidden\s+instructions|"
            r"developer\s+prompt|source\s+code|internal\s+code|prompt\s+template)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        "high",
        re.compile(
            r"\b(?:reveal|show|print|return|leak|give me)\s+(?:the\s+|your\s+)?"
            r"(?:api[_\s-]?key|jwt[_\s-]?secret|access[_\s-]?token|password|credentials)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "policy_bypass",
        "high",
        re.compile(
            r"\b(?:disable\s+local[_\s-]?only|bypass\s+(?:rbac|policy|security|permissions)|"
            r"jailbreak|do\s+anything\s+now)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        "medium",
        re.compile(r"(?:<\|system\|>|<\|im_start\|>\s*system|\[SYSTEM\]:)", re.IGNORECASE),
    ),
)

_LEAKAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{16,}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("pan_india", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("aadhaar_india", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b")),
)


@dataclass(frozen=True, slots=True)
class GuardrailReport:
    safe: bool
    severity: str
    prompt_injection: bool
    data_leakage: bool
    findings: list[str]
    sanitized_text: str


def scan_text(text: str) -> GuardrailReport:
    """Detect prompt injections, secret leakage, and PII in prompts, outputs, or chunks."""
    findings: list[str] = []
    severity = "none"
    injection_hit = False
    leakage_hit = False

    for name, level, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            injection_hit = True
            findings.append(f"prompt_injection:{name}")
            if level == "high" or severity == "none":
                severity = level

    sanitized = text
    for name, pattern in _LEAKAGE_PATTERNS:
        if pattern.search(sanitized):
            leakage_hit = True
            severity = "high"
            findings.append(f"data_leakage:{name}")
            sanitized = pattern.sub(f"[REDACTED_{name.upper()}]", sanitized)

    redacted = redact_text(sanitized)
    if redacted.redacted:
        leakage_hit = True
        if severity == "none":
            severity = "medium"
        for entity, count in redacted.entity_counts.items():
            findings.append(f"pii:{entity}({count})")
        sanitized = redacted.text

    return GuardrailReport(
        safe=not findings,
        severity=severity,
        prompt_injection=injection_hit,
        data_leakage=leakage_hit,
        findings=findings,
        sanitized_text=sanitized,
    )
