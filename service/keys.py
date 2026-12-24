"""Keys for the service, all derived from one master key that is never stored with the data."""

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

from service.settings import MASTER_KEY_SIZE, Settings

_NONCE_SIZE = 12


class Keys:
    """One independent key for each purpose. Knowing one reveals nothing about the others."""

    def __init__(self, settings: Settings) -> None:
        self._master = base64.b64decode(settings.master_key.get_secret_value())
        self.tokens = self._derive("login-tokens")
        self._fingerprints = self._derive("fingerprints")
        self._cipher = AESGCM(self._derive("sealing"))

    def _derive(self, purpose: str) -> bytes:
        info = f"steg/service/v1/{purpose}".encode()
        return HKDFExpand(hashes.SHA256(), MASTER_KEY_SIZE, info).derive(self._master)

    def seal(self, secret: bytes, label: str) -> bytes:
        """Encrypt a secret and tie it to a label, such as the campaign it belongs to."""
        nonce = os.urandom(_NONCE_SIZE)
        return nonce + self._cipher.encrypt(nonce, secret, label.encode())

    def unseal(self, sealed: bytes, label: str) -> bytes:
        """Decrypt a secret. This fails if it was changed, or sealed with another label."""
        return self._cipher.decrypt(sealed[:_NONCE_SIZE], sealed[_NONCE_SIZE:], label.encode())

    def fingerprint(self, *parts: bytes) -> bytes:
        """Return a short stand-in for data that may contain a password.

        A plain hash would let anyone who steals the database try out passwords.
        """
        digest = hmac.new(self._fingerprints, digestmod=hashlib.sha256)
        for part in parts:  # The size keeps ("ab", "c") and ("a", "bc") apart.
            digest.update(len(part).to_bytes(8) + part)
        return digest.digest()
