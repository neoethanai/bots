import httpx
import logging
from config import get_settings

logger = logging.getLogger("whatsapp")


async def send_message(to: str, text: str) -> bool:
    return await _send(to, {"type": "text", "text": {"body": text}})


async def send_interactive(to: str, payload: dict) -> bool:
    return await _send(to, payload)


async def _send(to: str, content: dict) -> bool:
    settings = get_settings()
    if not settings.whatsapp_token:
        logger.info(f"[MOCK] Would send to {to}: {content.get('text',{}).get('body', content)}")
        return True

    headers = {
        "Authorization": f"Bearer {settings.whatsapp_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        **content,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(settings.whatsapp_base_url, headers=headers, json=payload)
            if resp.status_code == 200:
                logger.info(f"Message sent to {to}")
                return True
            logger.error(f"Failed to {to}: {resp.status_code} {resp.text[:300]}")
            return False
    except httpx.TimeoutException:
        logger.error(f"Timeout sending to {to}")
        return False
    except Exception as e:
        logger.error(f"Error sending to {to}: {e}")
        return False


async def send_template(to: str, template_name: str, params: list[str], lang: str = "en") -> bool:
    settings = get_settings()
    if not settings.whatsapp_token:
        logger.info(f"[MOCK] Would send template {template_name} to {to}: {params}")
        return True

    headers = {
        "Authorization": f"Bearer {settings.whatsapp_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": lang},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}],
        },
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(settings.whatsapp_base_url, headers=headers, json=payload)
            return resp.status_code == 200
    except Exception as e:
        logger.error(f"Template error: {e}")
        return False


def validate_webhook(mode: str, token: str, expected: str) -> bool:
    return mode == "subscribe" and token == expected


def make_buttons(body_text: str, buttons: list[tuple[str, str]]) -> dict:
    return {
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": bid, "title": title[:20]}}
                    for bid, title in buttons[:3]
                ]
            },
        },
    }


def make_list(body_text: str, button_text: str, sections: list[dict]) -> dict:
    return {
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": body_text},
            "action": {
                "button": button_text[:20],
                "sections": sections,
            },
        },
    }
