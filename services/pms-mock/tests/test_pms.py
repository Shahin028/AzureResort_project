"""Unit tests for the legacy SOAP/XML PMS mock and offline outage toggle."""

from fastapi.testclient import TestClient

from app.main import app


def test_pms_soap_online_and_offline_toggle(tmp_path, monkeypatch):
    import app.main as pms_main

    monkeypatch.setattr(pms_main, "OUTBOX_DIR", tmp_path)
    client = TestClient(app)

    # Ensure online
    res_on = client.post("/admin/offline", json={"offline": False})
    assert res_on.status_code == 200
    assert res_on.json()["offline"] is False

    soap_body = """<?xml version="1.0" encoding="UTF-8"?>
    <soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:pms="http://resort.legacy.local/pms">
      <soapenv:Body>
        <pms:CheckInSyncRequest>
          <pms:BookingRef>RESORT-101</pms:BookingRef>
          <pms:RoomNumber>101</pms:RoomNumber>
        </pms:CheckInSyncRequest>
      </soapenv:Body>
    </soapenv:Envelope>"""

    ok = client.post("/soap/pms", content=soap_body, headers={"Content-Type": "application/xml"})
    assert ok.status_code == 200
    assert "<pms:Status>ACK</pms:Status>" in ok.text
    assert len(list(tmp_path.glob("*.xml"))) == 1

    # Simulate PMS outage -> 503
    client.post("/admin/offline", json={"offline": True})
    fail = client.post("/soap/pms", content=soap_body, headers={"Content-Type": "application/xml"})
    assert fail.status_code == 503

    # Restore online state
    client.post("/admin/offline", json={"offline": False})
