"""Cifrado de las llaves de pey y secretos de cada sitio.

En AWS usamos KMS (una llave para todo el servicio, cifrado directo porque los
secretos miden menos de 4 KB). En pruebas y en el servidor local,
PlainCrypto solo codifica en base64 y avisa en el nombre que no protege nada.
"""
from __future__ import annotations

import base64
import json
from typing import Protocol


class Crypto(Protocol):
    def seal(self, data: dict[str, str]) -> str: ...
    def open(self, blob: str) -> dict[str, str]: ...


class KmsCrypto:
    def __init__(self, key_id: str, client=None):
        import boto3

        self.key_id = key_id
        self.client = client or boto3.client("kms")

    def seal(self, data):
        out = self.client.encrypt(KeyId=self.key_id, Plaintext=json.dumps(data).encode(),
                                  EncryptionContext={"app": "peaje402"})
        return base64.b64encode(out["CiphertextBlob"]).decode()

    def open(self, blob):
        out = self.client.decrypt(CiphertextBlob=base64.b64decode(blob), EncryptionContext={"app": "peaje402"})
        return json.loads(out["Plaintext"])


class PlainCryptoForTests:
    def seal(self, data):
        return "plain:" + base64.b64encode(json.dumps(data).encode()).decode()

    def open(self, blob):
        assert blob.startswith("plain:")
        return json.loads(base64.b64decode(blob[len("plain:"):]))
