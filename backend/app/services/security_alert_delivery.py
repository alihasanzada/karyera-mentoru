import asyncio
from dataclasses import asdict
from http.client import HTTPSConnection, HTTPException
import json
import logging
from urllib.parse import SplitResult, urlsplit

from app.config import settings
from app.services.security_events import SecurityAlert, SecurityEvents


logger = logging.getLogger(__name__)


def _send(url: SplitResult, alert: SecurityAlert) -> None:
    target = url.path or "/"
    if url.query:
        target += "?" + url.query
    connection = HTTPSConnection(url.hostname, url.port, timeout=5)
    try:
        connection.request("POST", target, body=json.dumps(asdict(alert)), headers={"Content-Type": "application/json"})
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                logger.warning("security_alert_delivery_failed event=%s", alert.event)
    except (OSError, HTTPException, ValueError):
        # Exception messages may include the protected webhook URL.
        logger.warning("security_alert_delivery_failed event=%s", alert.event)
    finally:
        connection.close()


async def publish_security_alerts(events: SecurityEvents) -> None:
    alerts = events.flush()
    endpoint = settings.security_alert_webhook_url.get_secret_value()
    if not alerts or not endpoint:
        return
    try:
        url = urlsplit(endpoint)
        if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
            raise ValueError
        if url.port == 0:
            raise ValueError
    except ValueError:
        logger.warning("security_alert_delivery_failed reason=invalid_https_endpoint")
        return

    await asyncio.gather(*(asyncio.to_thread(_send, url, alert) for alert in alerts))
