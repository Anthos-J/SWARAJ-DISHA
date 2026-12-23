"""RFP PDF and plain-English brief parser with Gemini/Groq + deterministic fallback."""

from __future__ import annotations

import io
import json
import logging
import os
import re
from typing import Any, Optional

import httpx
from pypdf import PdfReader

from backend.schemas import MAX_BRIEF_CHARS, ClientBriefInput, ParsedBriefResponse

logger = logging.getLogger(__name__)

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 100


class PdfLimitError(ValueError):
    """Raised when an uploaded PDF is too large to parse safely."""


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract text content from an uploaded PDF file using pypdf."""
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise PdfLimitError(f"PDF is larger than the {MAX_PDF_BYTES // (1024 * 1024)} MB limit.")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    page_count = len(reader.pages)
    if page_count > MAX_PDF_PAGES:
        raise PdfLimitError(f"PDF has {page_count} pages; the limit is {MAX_PDF_PAGES}.")
    chunks: list[str] = []
    for page in reader.pages:
        try:
            txt = page.extract_text() or ""
            if txt.strip():
                chunks.append(txt.strip())
        except Exception:
            continue
    return "\n\n".join(chunks)


def deterministic_parse(raw_text: str, is_confidential: bool = False) -> ClientBriefInput:
    """Zero-failure deterministic regex & keyword extractor for client briefs."""
    text = raw_text.strip()
    lower = text.lower()

    # GPU SKU detection (ordered longest/most-specific first)
    gpu_patterns: list[tuple[str, str]] = [
        (r"\bgb300\b", "GB300"),
        (r"\bgb200\b", "GB200"),
        (r"\bb300\b", "B300"),
        (r"\bb200\b", "B200"),
        (r"\bgh200\b", "GH200"),
        (r"\bh200\b", "H200"),
        (r"\bh100\b", "H100 SXM"),
        (r"\bmi355x\b", "MI355X"),
        (r"\bmi350x\b", "MI350X"),
        (r"\bmi325x\b", "MI325X"),
        (r"\bmi300x\b", "MI300X"),
        (r"\ba100\b", "A100 80GB"),
        (r"\bl40s\b", "L40S"),
    ]
    requested_gpu: Optional[str] = None
    for pat, label in gpu_patterns:
        if re.search(pat, lower):
            requested_gpu = label
            break

    # Explicit GPU count detection (e.g., "64 NVIDIA B300 GPUs", "128-GPU GB200", "256x H200")
    requested_gpu_count: Optional[int] = None
    count_patterns = [
        r"\b(\d{1,5})\s*(?:-|\s)?\s*(?:nvidia\s+|amd\s+)?(?:gb300|gb200|b300|b200|gh200|h200|h100|mi355x|mi350x|mi300x|a100|l40s)?\s*gpus?\b",
        r"\b(\d{1,5})\s*[x×]\s*(?:gb300|gb200|b300|b200|h200|h100|mi350x|mi300x|a100)\b",
    ]
    for pat in count_patterns:
        m = re.search(pat, lower)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 131072:
                requested_gpu_count = val
                break

    # Model parameter size (e.g., "70B", "405B", "7B")
    model_params_b = 70.0
    pm = re.search(r"\b(\d{1,4}(?:\.\d+)?)\s*b(?:\s+model|\s+param|\s+multilingual|\s+llm|\b)", lower)
    if pm:
        val = float(pm.group(1))
        if 0.5 <= val <= 2000.0:
            model_params_b = val

    # Users (e.g., "1.5M users", "2M customers", "50,000 concurrent users")
    concurrent_users = 1000
    um = re.search(r"\b(\d+(?:,\d{3})*(?:\.\d+)?)\s*(m|million|k|thousand)?\s*(?:concurrent\s+)?(?:indian\s+|bfsi\s+|enterprise\s+)?(?:users|customers|requests)\b", lower)
    if um:
        num = float(um.group(1).replace(",", ""))
        unit = (um.group(2) or "").lower()
        if unit in ("m", "million"):
            num *= 1_000_000
        elif unit in ("k", "thousand"):
            num *= 1_000
        concurrent_users = int(min(50_000_000, max(0, num)))

    # Workload type detection
    has_train = any(w in lower for w in ("pre-train", "pretrain", "training", "train a ", "train "))
    has_infer = any(w in lower for w in ("inference", "infer", "serve ", "serving", "low-latency"))
    has_ft = any(w in lower for w in ("fine-tun", "finetun", "lora", "rag "))
    if ("hybrid" in lower) or (has_train and has_infer and ("cost-effectively" in lower or "resident" in lower)):
        workload_type = "hybrid_train_infer"
    elif has_ft and not has_train:
        workload_type = "fine_tuning"
    elif has_infer and not has_train:
        workload_type = "inference"
    else:
        workload_type = "pre_training"

    # Precision
    precision = "fp8" if "fp8" in lower else ("fp16" if "fp16" in lower else "bf16")

    # Ownership mode
    if any(w in lower for w in ("purchase", "build and own", "build-to-own", "own a turnkey", "turnkey", "buy ", "private ai factory", "capex")):
        ownership_mode = "build_own"
    elif any(w in lower for w in ("rent", "cloud", "gpuaas", "on-demand", "reserved", "subscription")):
        ownership_mode = "rent_cloud"
    else:
        ownership_mode = "either"

    # Region & Compliance
    compliance: list[str] = []
    residency_country: Optional[str] = None
    target_region: Optional[str] = None

    if "rbi" in lower:
        compliance.append("RBI")
    if "meity" in lower or "meghraj" in lower:
        compliance.append("MeitY")
    if "stqc" in lower:
        compliance.append("STQC")
    if "gdpr" in lower:
        compliance.append("GDPR")
    if "sebi" in lower:
        compliance.append("SEBI")
    if "iso27001" in lower or "iso 27001" in lower:
        compliance.append("ISO27001")
    if "soc2" in lower or "soc 2" in lower:
        compliance.append("SOC2")

    if any(w in lower for w in ("india", "indian", "mumbai", "noida", "nashik", "bengaluru", "rbi", "meity")):
        target_region = "India"
        if any(w in lower for w in ("residency", "resident", "sovereign", "rbi", "meity")):
            residency_country = "India"
            if "India_Data_Residency" not in compliance:
                compliance.append("India_Data_Residency")
    elif any(w in lower for w in ("gdpr", "europe", "eu ")):
        target_region = "EU"
        residency_country = "EU"
    elif "uae" in lower or "abu dhabi" in lower or "dubai" in lower:
        target_region = "United Arab Emirates"
        residency_country = "United Arab Emirates"
    elif "saudi" in lower or "ksa" in lower or "riyadh" in lower:
        target_region = "Saudi Arabia"
        residency_country = "Saudi Arabia"
    elif "apac" in lower or "sydney" in lower or "australia" in lower or "singapore" in lower:
        target_region = "APAC"

    # Timeline weeks
    timeline_weeks = 13
    tw = re.search(r"\b(\d{1,3})\s*days?\b", lower)
    wm = re.search(r"\b(\d{1,3})\s*weeks?\b", lower)
    mm = re.search(r"\b(\d{1,2})\s*(?:-\s*)?months?\s*(?:deadline|timeline|handover|delivery|within)?\b", lower)
    if tw:
        timeline_weeks = max(1, round(int(tw.group(1)) / 7))
    elif wm:
        timeline_weeks = max(1, int(wm.group(1)))
    elif mm and "contract" not in text[max(0, mm.start() - 10):mm.end() + 15].lower():
        timeline_weeks = max(4, int(mm.group(1)) * 4)

    # Contract months
    contract_months = 36
    cm = re.search(r"\b(\d{1,2})\s*(?:-|\s)?months?\s*contract\b", lower)
    cy = re.search(r"\b(\d{1,2})\s*(?:-|\s)?(?:year|yr)\s*(?:contract|term|reserved)?\b", lower)
    if cm:
        contract_months = max(1, min(120, int(cm.group(1))))
    elif cy:
        contract_months = max(12, min(120, int(cy.group(1)) * 12))

    # Client name heuristics
    client_name = "Confidential Enterprise Client" if is_confidential else "Enterprise AI Prospect"
    if "bfsi" in lower or "bank" in lower:
        client_name = "Confidential BFSI Bank" if is_confidential else "Indian BFSI Bank"

    return ClientBriefInput(
        client_name=client_name,
        is_confidential=is_confidential,
        raw_input_text=text,
        workload_type=workload_type,
        model_params_b=model_params_b,
        concurrent_users=concurrent_users,
        precision=precision,
        requested_gpu=requested_gpu,
        requested_gpu_count=requested_gpu_count,
        ownership_mode=ownership_mode,
        target_region=target_region,
        residency_country=residency_country,
        compliance_required=compliance,
        timeline_weeks=timeline_weeks,
        contract_months=contract_months,
    )


_LLM_SYSTEM_PROMPT = """Extract a structured AI Factory requirement JSON strictly matching these fields:
{
  "client_name": string,
  "workload_type": "pre_training" | "fine_tuning" | "inference" | "hybrid_train_infer",
  "model_params_b": number,
  "concurrent_users": integer,
  "precision": "fp16" | "bf16" | "fp8",
  "requested_gpu": string or null,
  "requested_gpu_count": integer or null,
  "ownership_mode": "rent_cloud" | "build_own" | "either",
  "target_region": string or null,
  "residency_country": string or null,
  "compliance_required": array of strings,
  "timeline_weeks": integer,
  "contract_months": integer,
  "max_budget_usd": number or null
}
Return ONLY raw JSON with no markdown fences."""


def _try_gemini_parse(raw_text: str, is_confidential: bool) -> Optional[ClientBriefInput]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    from google import genai  # type: ignore

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=f"{_LLM_SYSTEM_PROMPT}\n\nClient RFP / Brief:\n{raw_text[:12000]}",
    )
    txt = (resp.text or "").strip().strip("`")
    if txt.startswith("json"):
        txt = txt[4:].strip()
    payload = json.loads(txt)
    payload["is_confidential"] = is_confidential
    payload["raw_input_text"] = raw_text
    return ClientBriefInput(**payload)


def _try_groq_parse(raw_text: str, is_confidential: bool) -> Optional[ClientBriefInput]:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                    {"role": "user", "content": raw_text[:12000]},
                ],
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
            },
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
    payload = json.loads(content)
    payload["is_confidential"] = is_confidential
    payload["raw_input_text"] = raw_text
    return ClientBriefInput(**payload)


def parse_brief(
    raw_text: Optional[str] = None,
    pdf_bytes: Optional[bytes] = None,
    is_confidential: bool = False,
) -> ParsedBriefResponse:
    """Parse raw text or PDF into validated ClientBriefInput with guaranteed fallback."""
    warnings: list[str] = []
    combined_parts: list[str] = []
    if raw_text and raw_text.strip():
        combined_parts.append(raw_text.strip())
    if pdf_bytes:
        try:
            pdf_text = extract_text_from_pdf(pdf_bytes)
            if pdf_text:
                combined_parts.append(pdf_text)
            else:
                warnings.append("PDF contained no extractable text (possibly scanned image).")
        except PdfLimitError:
            raise
        except Exception:
            logger.warning("PDF text extraction failed", exc_info=True)
            warnings.append("This PDF could not be read. Paste the text instead.")

    combined = "\n\n".join(combined_parts).strip()
    if not combined:
        combined = "Enterprise AI cluster requirement"
        warnings.append("Empty brief text supplied; populated baseline defaults.")
    if len(combined) > MAX_BRIEF_CHARS:
        combined = combined[:MAX_BRIEF_CHARS]
        warnings.append(f"Only the first {MAX_BRIEF_CHARS:,} characters were read.")

    # Attempt optional LLM parsers first. Confidential text never leaves this server.
    llm_parsers = () if is_confidential else (("gemini", _try_gemini_parse), ("groq", _try_groq_parse))
    if is_confidential:
        warnings.append("Confidential brief: parsed on this server only, no external AI used.")
    for provider_name, fn in llm_parsers:
        try:
            parsed = fn(combined, is_confidential)
            if parsed is not None:
                return ParsedBriefResponse(
                    parser_mode="llm",
                    parser_provider=provider_name,
                    extracted_text_preview=combined[:600],
                    spec=parsed,
                    warnings=warnings,
                )
        except Exception as exc:
            warnings.append(f"{provider_name} parser unavailable ({type(exc).__name__}); used fallback.")

    fallback_spec = deterministic_parse(combined, is_confidential=is_confidential)
    return ParsedBriefResponse(
        parser_mode="deterministic_fallback",
        parser_provider="regex_keyword_engine",
        extracted_text_preview=combined[:600],
        spec=fallback_spec,
        warnings=warnings,
    )
