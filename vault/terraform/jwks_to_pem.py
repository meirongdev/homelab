"""JWKS（stdin）→ PEM 公钥（stdout），给 jwt-oracle 挂载验签用。

入口是 justfile 的 `oracle-sa-pubkey` 配方；只认 RSA。JWKS 里有几把就输出几把
（k3s 轮换签名密钥期间可能同时有两把），oracle-jwt-auth.tf 会逐把拆开交给 Vault。
"""

import base64
import json
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers


def b64url_int(s: str) -> int:
    return int.from_bytes(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)), "big")


keys = json.load(sys.stdin).get("keys") or []
if not keys:
    sys.exit("JWKS has no keys")
for k in keys:
    if k.get("kty") != "RSA":
        sys.exit(f"unsupported key type {k.get('kty')!r} (kid={k.get('kid')})")
    pub = RSAPublicNumbers(b64url_int(k["e"]), b64url_int(k["n"])).public_key()
    pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    sys.stdout.write(pem.decode())
