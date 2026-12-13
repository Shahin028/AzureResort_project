"""Ensures the Debezium PostgreSQL CDC connector is registered once `public.rooms` exists."""

import logging

import httpx
from sqlalchemy.engine import make_url

from app.config import settings
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.debezium")

DEBEZIUM_URL = "http://debezium:8083"
CONNECTOR_NAME = "hotel-rooms-cdc"


async def ensure_debezium_connector() -> None:
    """Register `hotel-rooms-cdc` if Debezium is reachable and the connector is missing."""
    if settings.CDC_MODE != "debezium":
        return

    db_url = make_url(settings.DATABASE_URL)
    config_payload = {
        "name": CONNECTOR_NAME,
        "config": {
            "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
            "tasks.max": "1",
            "database.hostname": db_url.host or "postgres",
            "database.port": str(db_url.port or 5432),
            "database.user": db_url.username or "hotel_admin",
            "database.password": db_url.password or "",
            "database.dbname": db_url.database or "hotel_db",
            "topic.prefix": "db",
            "table.include.list": "public.rooms",
            "plugin.name": "pgoutput",
            "publication.autocreate.mode": "filtered",
            "slot.name": "hotel_rooms_slot",
            "key.converter": "org.apache.kafka.connect.json.JsonConverter",
            "key.converter.schemas.enable": "false",
            "value.converter": "org.apache.kafka.connect.json.JsonConverter",
            "value.converter.schemas.enable": "false",
            "transforms": "route",
            "transforms.route.type": "org.apache.kafka.connect.transforms.RegexRouter",
            "transforms.route.regex": "db\\.public\\.rooms",
            "transforms.route.replacement": "db.rooms",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            check = await client.get(f"{DEBEZIUM_URL}/connectors/{CONNECTOR_NAME}/status")
            if check.status_code == 200:
                status_data = check.json()
                tasks = status_data.get("tasks", [])
                failed = [t for t in tasks if t.get("state") != "RUNNING"]
                if not failed and tasks:
                    log_event(
                        logger,
                        logging.INFO,
                        "debezium_connector_ready",
                        "Debezium connector and task are RUNNING",
                        connector=CONNECTOR_NAME,
                    )
                    return

                # Task likely failed during P2 boot before P3 created `public.rooms`; restart it
                restart = await client.post(
                    f"{DEBEZIUM_URL}/connectors/{CONNECTOR_NAME}/restart?includeTasks=true&onlyFailed=true"
                )
                log_event(
                    logger,
                    logging.INFO,
                    "debezium_connector_restarted",
                    f"Restarted Debezium connector/tasks (status {restart.status_code})",
                    connector=CONNECTOR_NAME,
                    previous_failed=[t.get("trace", "")[:240] for t in failed],
                )
                return

            create = await client.post(f"{DEBEZIUM_URL}/connectors", json=config_payload)
            if create.status_code in (200, 201, 409):
                log_event(
                    logger,
                    logging.INFO,
                    "debezium_connector_registered",
                    "Registered Debezium PostgreSQL CDC connector for public.rooms",
                    connector=CONNECTOR_NAME,
                )
            else:
                log_event(
                    logger,
                    logging.WARNING,
                    "debezium_register_failed",
                    f"Debezium registration returned {create.status_code}: {create.text}",
                )
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "debezium_unreachable",
            f"Skipping Debezium auto-registration ({exc})",
        )
