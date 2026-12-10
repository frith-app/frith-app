"""Time-based one-time passwords (RFC 6238, SHA-1, 6 digits, 30 s) and recovery codes. Standard library only.

Pure functions, no I/O. The caller stores the secret and the last accepted step per account:
verify() accepts the previous, current and next step and only a step newer than last_step, so a
code can't be used twice.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

DIGITS = 6
PERIOD = 30
WINDOW = 1
RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"   # no I L O U 0 1
RECOVERY_COUNT = 10
RECOVERY_LEN = 10


def generate_secret():
    """20 random bytes as unpadded base32."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret_b32):
    s = str(secret_b32 or "").strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(secret_b32, counter, digits=DIGITS):
    mac = hmac.new(_key(secret_b32), struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    num = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return str(num % (10 ** digits)).zfill(digits)


def step_at(now=None, period=PERIOD):
    return int((time.time() if now is None else now) // period)


def totp_at(secret_b32, now=None):
    return hotp(secret_b32, step_at(now))


def normalize_code(raw):
    s = "".join(str(raw or "").split())
    return s if len(s) == DIGITS and s.isdigit() else None


def verify(secret_b32, code, last_step=0, now=None):
    """The matched step (an int newer than last_step), or None."""
    code = normalize_code(code)
    if not code:
        return None
    try:
        cur = step_at(now)
        match = None
        for step in (cur - WINDOW, cur, cur + WINDOW):
            ok = hmac.compare_digest(hotp(secret_b32, step), code)
            if ok and step > last_step and (match is None or step > match):
                match = step
        return match
    except (ValueError, TypeError):
        return None


def otpauth_uri(secret_b32, email, issuer="Shiel"):
    label = urllib.parse.quote(f"{issuer}:{email}", safe="")
    q = urllib.parse.urlencode({"secret": secret_b32, "issuer": issuer, "algorithm": "SHA1",
                                "digits": DIGITS, "period": PERIOD}, quote_via=urllib.parse.quote)
    return f"otpauth://totp/{label}?{q}"


def new_recovery_codes(n=RECOVERY_COUNT):
    """n codes shown as XXXXX-XXXXX."""
    out = []
    for _ in range(n):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LEN))
        out.append(raw[:5] + "-" + raw[5:])
    return out


def normalize_recovery(raw):
    s = "".join(c for c in str(raw or "").upper() if c.isalnum())
    return s if len(s) == RECOVERY_LEN and all(c in RECOVERY_ALPHABET for c in s) else None


def hash_recovery(raw):
    n = normalize_recovery(raw)
    return hashlib.sha256(n.encode()).hexdigest() if n else None
