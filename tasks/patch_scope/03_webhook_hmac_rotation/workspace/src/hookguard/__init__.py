"""hookguard: HMAC-SHA256 webhook signing and verification."""
from .errors import (
    MalformedHeaderError,
    SignatureError,
    SignatureMismatchError,
    TimestampExpiredError,
)
from .parser import ParsedSignature, parse_signature_header
from .signer import WebhookSigner
from .verifier import WebhookVerifier

__all__ = [
    "MalformedHeaderError",
    "ParsedSignature",
    "SignatureError",
    "SignatureMismatchError",
    "TimestampExpiredError",
    "WebhookSigner",
    "WebhookVerifier",
    "parse_signature_header",
]
__version__ = "1.4.0"
