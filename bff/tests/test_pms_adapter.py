"""Unit tests for the legacy PMS anti-corruption layer SOAP XML builders."""

import uuid
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from app.services.pms_adapter import build_checkin_soap, build_checkout_soap


def test_build_checkin_and_checkout_soap_valid_xml():
    guest = SimpleNamespace(full_name="Aarav & Mehta", id_verification_status="ID_VERIFIED")
    room = SimpleNamespace(room_number="101")
    booking = SimpleNamespace(id=uuid.uuid4(), booking_ref="RESORT-101", guest=guest, room=room)

    checkin_xml = build_checkin_soap(booking)
    root_in = ET.fromstring(checkin_xml)
    guest_el = root_in.find(".//{http://resort.legacy.local/pms}GuestName")
    assert guest_el is not None and guest_el.text == "Aarav & Mehta"

    folio_rows = [
        SimpleNamespace(category="ROOM", amount_cents=25000, description="Resort stay"),
        SimpleNamespace(category="DINING", amount_cents=1400, description="Masala Dosa"),
    ]
    checkout_xml = build_checkout_soap(booking, folio_rows)
    root_out = ET.fromstring(checkout_xml)
    xml_text = ET.tostring(root_out, encoding="unicode")
    assert "26400" in xml_text
    assert "Masala Dosa" in xml_text
