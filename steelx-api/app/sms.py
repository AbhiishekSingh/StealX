"""SMS sending. The real provider is decision N7 (not chosen yet).

Development uses ConsoleSender: the code is logged and, with STEELX_OTP_DEV_MODE, returned by
the API so the web page can show it. enforce_safe_settings() refuses dev mode in production.
"""
import logging
from typing import Protocol

log = logging.getLogger("steelx.sms")


class SmsSender(Protocol):
    def send_otp(self, phone: str, code: str) -> None: ...


class ConsoleSender:
    def send_otp(self, phone: str, code: str) -> None:
        log.info("DEV OTP for %s: %s", phone[:3] + "******" + phone[-4:], code)


_sender: SmsSender = ConsoleSender()


def get_sms_sender() -> SmsSender:
    return _sender


def set_sms_sender(sender: SmsSender) -> None:
    global _sender
    _sender = sender
