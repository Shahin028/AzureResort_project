"""
Mock Legacy On-Premises Java-Style SOAP/XML PMS (:8002).
Simulates an external Property Management System behind an on-prem VPN/gateway,
with an interactive offline toggle to demonstrate BFF queue buffering & reconciliation.
"""

import json
import logging
import os
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from defusedxml import ElementTree as ET
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel


def _resolve_outbox_dir() -> Path:
    default_dir = Path(__file__).resolve().parent.parent / "outbox_queue"
    candidate = Path(os.getenv("PMS_OUTBOX_DIR") or default_dir)
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    except PermissionError:
        fallback = Path(tempfile.gettempdir()) / "pms_outbox_queue"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


OUTBOX_DIR = _resolve_outbox_dir()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname,
                "service": "pms-mock",
                "event": getattr(record, "event", record.funcName or "log"),
                "message": record.getMessage(),
            }
        )


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logging.getLogger().handlers = [handler]
logging.getLogger().setLevel(logging.INFO)
logger = logging.getLogger("hotel.pms_mock")

PMS_SOAP_REQUESTS_TOTAL = Counter(
    "pms_mock_soap_requests_total",
    "Total SOAP requests received by legacy PMS mock",
    ["operation", "outcome"],
)
PMS_OFFLINE_GAUGE = Gauge(
    "pms_mock_offline_mode",
    "1 if legacy PMS mock is simulating an outage, 0 otherwise",
)

_offline_mode = os.getenv("PMS_OFFLINE_SIMULATE", "false").lower() == "true"
PMS_OFFLINE_GAUGE.set(1 if _offline_mode else 0)

app = FastAPI(title="Legacy On-Prem SOAP PMS Mock", version="1.0.0")


class OfflineToggle(BaseModel):
    offline: bool


@app.get("/health")
async def health() -> dict:
    return {"status": "offline_simulated" if _offline_mode else "ok", "offline": _offline_mode}


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/admin/offline")
async def get_offline_status() -> dict:
    return {"offline": _offline_mode}


@app.post("/admin/offline")
async def set_offline_status(body: OfflineToggle) -> dict:
    global _offline_mode
    _offline_mode = body.offline
    PMS_OFFLINE_GAUGE.set(1 if _offline_mode else 0)
    logger.info(
        f"PMS offline simulation set to {_offline_mode}",
        extra={"event": "pms_offline_toggled"},
    )
    return {"offline": _offline_mode}


@app.get("/admin/received")
async def list_received_xml() -> dict:
    files = sorted(OUTBOX_DIR.glob("*.xml"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "count": len(files),
        "files": [
            {"filename": f.name, "size_bytes": f.stat().st_size, "xml": f.read_text(encoding="utf-8")}
            for f in files[:25]
        ],
    }


@app.post("/soap/pms")
async def handle_soap_request(request: Request) -> Response:
    """Accept legacy SOAP/XML messages and persist XML files when online."""
    raw_xml = (await request.body()).decode("utf-8", errors="replace")

    if _offline_mode:
        PMS_SOAP_REQUESTS_TOTAL.labels(operation="soap", outcome="503_offline").inc()
        logger.warning(
            "Rejected SOAP request because legacy PMS is offline",
            extra={"event": "pms_offline_reject"},
        )
        raise HTTPException(status_code=503, detail="Legacy on-prem PMS is temporarily offline")

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        PMS_SOAP_REQUESTS_TOTAL.labels(operation="soap", outcome="400_bad_xml").inc()
        raise HTTPException(status_code=400, detail=f"Invalid SOAP XML: {exc}") from exc

    # Extract operation tag name inside SOAP Body
    op_name = "UnknownOperation"
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in ("CheckInSyncRequest", "CheckoutSyncRequest", "FolioSyncRequest", "ReconcileRequest"):
            op_name = tag
            break

    tx_id = f"PMS-{uuid.uuid4().hex[:10].upper()}"
    out_file = OUTBOX_DIR / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{op_name}_{tx_id}.xml"
    out_file.write_text(raw_xml, encoding="utf-8")

    PMS_SOAP_REQUESTS_TOTAL.labels(operation=op_name, outcome="200_ack").inc()
    logger.info(
        f"Processed SOAP {op_name} ({tx_id})",
        extra={"event": "pms_soap_ack"},
    )

    ack_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:pms="http://resort.legacy.local/pms">
  <soapenv:Body>
    <pms:SyncResponse>
      <pms:TransactionId>{tx_id}</pms:TransactionId>
      <pms:Operation>{op_name}</pms:Operation>
      <pms:Status>ACK</pms:Status>
    </pms:SyncResponse>
  </soapenv:Body>
</soapenv:Envelope>"""
    return Response(content=ack_xml, media_type="application/xml")
