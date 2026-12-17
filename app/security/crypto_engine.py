import base64
import os
import secrets
import unicodedata
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.config import settings

ZK_PREFIX = "enc:v1:"
ENCLAVE_PREFIX = "senc:v1:"
SHREDDED_PLACEHOLDER = "[DADO DESTRUÍDO POR CRYPTO-SHREDDING]"
ZK_VERIFIER_MAGIC = "FAMILIA_OS_ZK_VALID_V1"
ZK_DEFAULT_ITERATIONS = 310000
_HKDF_STATIC_SALT = b"familia-os-muse-enclave-hkdf-v1"


def generate_shred_salt() -> str:
    return secrets.token_hex(32)


def generate_zk_salt_b64(num_bytes: int = 16) -> str:
    return base64.b64encode(os.urandom(num_bytes)).decode("ascii")


def derive_enclave_key(
    familia_id: str,
    escopo: str = "familia",
    usuario_id: Optional[str] = None,
    shred_salt: str = "default",
    server_key: Optional[str] = None,
) -> bytes:
    if not familia_id:
        raise ValueError("familia_id é obrigatório para derivar chave do enclave.")

    escopo_norm = (escopo or "familia").strip().lower()
    salt_ctx = shred_salt or "default"

    if escopo_norm == "pessoal":
        if not usuario_id:
            raise ValueError("usuario_id é obrigatório para o escopo 'pessoal'.")
        info = f"pessoal:{familia_id}:{usuario_id}:{salt_ctx}".encode("utf-8")
    elif escopo_norm == "familia":
        info = f"familia:{familia_id}:{salt_ctx}".encode("utf-8")
    else:
        raise ValueError(f"Escopo inválido para o enclave: {escopo}")

    master = (server_key or settings.SERVER_ENCRYPTION_KEY).encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_STATIC_SALT,
        info=info,
    )
    return hkdf.derive(master)


def encrypt_enclave(
    plaintext: str,
    familia_id: str,
    escopo: str = "familia",
    usuario_id: Optional[str] = None,
    shred_salt: str = "default",
    server_key: Optional[str] = None,
) -> str:
    if plaintext is None:
        return ""
    if not isinstance(plaintext, str):
        plaintext = str(plaintext)

    if plaintext.startswith(ZK_PREFIX):
        return plaintext

    key = derive_enclave_key(
        familia_id=familia_id,
        escopo=escopo,
        usuario_id=usuario_id,
        shred_salt=shred_salt,
        server_key=server_key,
    )
    iv = os.urandom(12)
    ciphertext_tag = AESGCM(key).encrypt(iv, plaintext.encode("utf-8"), None)
    iv_b64 = base64.b64encode(iv).decode("ascii")
    ct_b64 = base64.b64encode(ciphertext_tag).decode("ascii")
    return f"{ENCLAVE_PREFIX}{iv_b64}:{ct_b64}"


def decrypt_enclave(
    payload: Optional[str],
    familia_id: str,
    escopo: str = "familia",
    usuario_id: Optional[str] = None,
    shred_salt: str = "default",
    server_key: Optional[str] = None,
) -> str:
    if payload is None:
        return ""
    if not isinstance(payload, str):
        payload = str(payload)

    if payload.startswith(ZK_PREFIX):
        return payload

    if not payload.startswith(ENCLAVE_PREFIX):
        return payload

    partes = payload.split(":")
    if len(partes) != 4:
        return SHREDDED_PLACEHOLDER

    try:
        iv = base64.b64decode(partes[2])
        ciphertext_tag = base64.b64decode(partes[3])
        if len(iv) != 12 or len(ciphertext_tag) < 16:
            return SHREDDED_PLACEHOLDER

        key = derive_enclave_key(
            familia_id=familia_id,
            escopo=escopo,
            usuario_id=usuario_id,
            shred_salt=shred_salt,
            server_key=server_key,
        )
        plaintext_bytes = AESGCM(key).decrypt(iv, ciphertext_tag, None)
        return plaintext_bytes.decode("utf-8")
    except Exception:
        return SHREDDED_PLACEHOLDER


def derive_zk_key_v1(
    passphrase: str,
    salt_b64: str,
    iterations: int = ZK_DEFAULT_ITERATIONS,
) -> bytes:
    if not passphrase:
        raise ValueError("A chave mestra Zero-Knowledge não pode ser vazia.")
    normalized_pass = unicodedata.normalize("NFC", passphrase).encode("utf-8")
    salt = base64.b64decode(salt_b64)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=int(iterations),
    )
    return kdf.derive(normalized_pass)


def encrypt_zk_v1(
    plaintext: str,
    passphrase: str,
    salt_b64: str,
    iterations: int = ZK_DEFAULT_ITERATIONS,
    iv: Optional[bytes] = None,
) -> str:
    key = derive_zk_key_v1(passphrase=passphrase, salt_b64=salt_b64, iterations=iterations)
    nonce = iv if iv is not None else os.urandom(12)
    if len(nonce) != 12:
        raise ValueError("O IV do AES-256-GCM deve ter exatamente 12 bytes.")
    ciphertext_tag = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    iv_b64 = base64.b64encode(nonce).decode("ascii")
    ct_b64 = base64.b64encode(ciphertext_tag).decode("ascii")
    return f"{ZK_PREFIX}{iv_b64}:{ct_b64}"


def decrypt_zk_v1(
    payload: str,
    passphrase: str,
    salt_b64: str,
    iterations: int = ZK_DEFAULT_ITERATIONS,
) -> str:
    if not isinstance(payload, str) or not payload.startswith(ZK_PREFIX):
        raise ValueError("Payload inválido para Camada 1 Zero-Knowledge (esperado prefixo enc:v1:).")
    partes = payload.split(":")
    if len(partes) != 4:
        raise ValueError("Formato enc:v1 malformado.")

    iv = base64.b64decode(partes[2])
    ciphertext_tag = base64.b64decode(partes[3])
    if len(iv) != 12 or len(ciphertext_tag) < 16:
        raise ValueError("Tamanho de IV ou tag GCM inválido.")

    key = derive_zk_key_v1(passphrase=passphrase, salt_b64=salt_b64, iterations=iterations)
    plaintext_bytes = AESGCM(key).decrypt(iv, ciphertext_tag, None)
    return plaintext_bytes.decode("utf-8")


def create_zk_verifier(
    passphrase: str,
    salt_b64: str,
    iterations: int = ZK_DEFAULT_ITERATIONS,
) -> str:
    return encrypt_zk_v1(
        plaintext=ZK_VERIFIER_MAGIC,
        passphrase=passphrase,
        salt_b64=salt_b64,
        iterations=iterations,
    )


def verify_zk_verifier(
    verificador_zk: str,
    passphrase: str,
    salt_b64: str,
    iterations: int = ZK_DEFAULT_ITERATIONS,
) -> bool:
    try:
        resultado = decrypt_zk_v1(
            payload=verificador_zk,
            passphrase=passphrase,
            salt_b64=salt_b64,
            iterations=iterations,
        )
        return resultado == ZK_VERIFIER_MAGIC
    except Exception:
        return False
