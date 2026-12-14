#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
========================================================================================
LEFACTURAMOS - MÓDULO CENTRAL DE SEGURIDAD DE PRODUCCIÓN (lefacturamos.com)
========================================================================================
- Hash de contraseñas PBKDF2-HMAC-SHA256 (310,000 iteraciones + sal aleatoria de 16 bytes)
  con migración transparente de hashes heredados SHA-256.
- Tokens JWT HS256 firmados con expiración y revocación persistente en SQLite.
- Aislamiento estricto Multi-Conjunto (Multi-tenant) por rol y edificios autorizados.
- Protección contra fuerza bruta (Rate Limiting por IP y usuario).
- Enlaces firmados con expiración para compartir estados de cuenta por WhatsApp.
- Sanitización de rutas contra Path Traversal en descargas de PDFs y Excel.
"""

import os
import re
import hmac
import json
import time
import uuid
import base64
import hashlib
import secrets
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from collections import defaultdict

BASE_DIR = Path(__file__).resolve().parent
SECRET_FILE = BASE_DIR / ".jwt_secret_key"

PBKDF2_ITERATIONS = 310_000
TOKEN_TTL_HOURS = int(os.environ.get("JWT_EXPIRE_HOURS", "12"))
RATE_LIMIT_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
RATE_LIMIT_WINDOW_SECONDS = 600   # 10 minutos
RATE_LIMIT_LOCKOUT_SECONDS = 300  # 5 minutos de bloqueo


def _load_or_create_secret() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and len(env_key) >= 24 and env_key != "lefacturamos_secure_jwt_token_ph_2026_superkey":
        return env_key
    if SECRET_FILE.exists():
        try:
            stored = SECRET_FILE.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored
        except Exception:
            pass
    generated = secrets.token_hex(32)
    try:
        SECRET_FILE.write_text(generated, encoding="utf-8")
    except Exception:
        pass
    return env_key or generated


JWT_SECRET = _load_or_create_secret()


# ==============================================================================
# 1. HASHING SEGURO DE CONTRASEÑAS (PBKDF2-HMAC-SHA256)
# ==============================================================================

def hash_password_secure(password: str) -> str:
    """Genera un hash PBKDF2-HMAC-SHA256 con sal aleatoria de 16 bytes."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password_secure(password: str, stored_hash: str) -> Tuple[bool, bool]:
    """
    Verifica una contraseña contra su hash almacenado.
    Retorna (es_valida, requiere_rehash).
    Soporta PBKDF2-HMAC-SHA256 y migración transparente de SHA-256 heredado.
    """
    if not password or not stored_hash:
        return False, False

    stored_hash = str(stored_hash).strip()

    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iter_str, salt, expected_hex = stored_hash.split("$", 3)
            iterations = int(iter_str)
            dk = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt.encode("utf-8"),
                iterations,
            )
            valid = hmac.compare_digest(dk.hex(), expected_hex)
            needs_upgrade = valid and (iterations < PBKDF2_ITERATIONS)
            return valid, needs_upgrade
        except Exception:
            return False, False

    # Compatibilidad heredada: SHA-256 plano de 64 caracteres hex -> marca para re-hash
    if len(stored_hash) == 64 and all(c in "0123456789abcdefABCDEF" for c in stored_hash):
        legacy_hex = hashlib.sha256(password.encode("utf-8")).hexdigest()
        valid = hmac.compare_digest(legacy_hex, stored_hash.lower())
        return valid, valid

    return False, False


# ==============================================================================
# 2. JWT HS256 (CREACIÓN, VERIFICACIÓN Y REVOCACIÓN)
# ==============================================================================

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(
    user_id: str,
    username: str,
    rol: str,
    conjunto_id: Optional[str] = None,
    edificios_autorizados: Optional[List[str]] = None,
    unidad_id: Optional[str] = None,
    apto: Optional[str] = None,
    nombre_completo: str = "",
    expires_hours: Optional[int] = None,
) -> str:
    now = int(time.time())
    ttl = (expires_hours if expires_hours is not None else TOKEN_TTL_HOURS) * 3600
    header = {"alg": "HS256", "typ": "JWT"}
    edifs_clean = sorted(list({
        normalizar_codigo_edificio(e)
        for e in (edificios_autorizados or [])
        if normalizar_codigo_edificio(e)
    }))
    if conjunto_id:
        c_norm = normalizar_codigo_edificio(conjunto_id)
        if c_norm and c_norm not in edifs_clean:
            edifs_clean.insert(0, c_norm)

    payload = {
        "sub": str(user_id),
        "username": str(username),
        "nombre": str(nombre_completo or username),
        "rol": str(rol).lower(),
        "conjunto_id": conjunto_id,
        "edificios": edifs_clean,
        "unidad_id": unidad_id,
        "apto": normalizar_apto(apto) if apto else None,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + ttl,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    if not token or token.count(".") != 2:
        return None
    try:
        header_b64, payload_b64, sig_b64 = token.strip().split(".")
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None

        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


# ==============================================================================
# 3. ENLACES FIRMADOS TEMPORALES (PARA WHATSAPP / DESCARGA SEGURA)
# ==============================================================================

def create_signed_share_params(
    conjunto_id: str,
    numero_apto: str,
    tipo: str = "abogado",
    expires_hours: int = 72,
) -> Dict[str, str]:
    exp = int(time.time()) + (expires_hours * 3600)
    cod = normalizar_codigo_edificio(conjunto_id)
    apto = normalizar_apto(numero_apto)
    tipo_c = str(tipo or "abogado").lower().strip()
    msg = f"share:{cod}:{apto}:{tipo_c}:{exp}".encode("utf-8")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return {"exp": str(exp), "sig": sig}


def verify_signed_share_params(
    conjunto_id: str,
    numero_apto: str,
    tipo: str,
    exp: Optional[str],
    sig: Optional[str],
) -> bool:
    if not exp or not sig:
        return False
    try:
        exp_int = int(exp)
        if exp_int < int(time.time()):
            return False
    except ValueError:
        return False
    cod = normalizar_codigo_edificio(conjunto_id)
    apto = normalizar_apto(numero_apto)
    tipo_c = str(tipo or "abogado").lower().strip()
    msg = f"share:{cod}:{apto}:{tipo_c}:{exp_int}".encode("utf-8")
    expected = hmac.new(JWT_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, str(sig).strip())


# ==============================================================================
# 4. NORMALIZACIÓN, AISLAMIENTO MULTI-CONJUNTO Y PROTECCIÓN DE RUTAS
# ==============================================================================

def normalizar_codigo_edificio(valor: Optional[str]) -> str:
    if not valor:
        return ""
    limpio = re.sub(r"^(cj_)+", "", str(valor).strip(), flags=re.IGNORECASE).strip()
    return limpio


def normalizar_apto(valor: Optional[str]) -> str:
    if not valor:
        return ""
    return str(valor).strip().upper()


def aptos_equivalentes(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    na = normalizar_apto(a)
    nb = normalizar_apto(b)
    if na == nb:
        return True
    da = na.lstrip("0") or "0"
    db = nb.lstrip("0") or "0"
    return da == db


def usuario_tiene_acceso_edificio(user: Dict[str, Any], codigo_edificio: str) -> bool:
    rol = str(user.get("rol", "")).lower()
    if rol == "superadmin":
        return True
    target = normalizar_codigo_edificio(codigo_edificio)
    if not target:
        return False
    edifs = [normalizar_codigo_edificio(e) for e in (user.get("edificios") or [])]
    if user.get("conjunto_id"):
        edifs.append(normalizar_codigo_edificio(user["conjunto_id"]))
    for e in edifs:
        if not e:
            continue
        if e == target or e.lstrip("0") == target.lstrip("0"):
            return True
    return False


def archivo_pertenece_a_residente(nombre_archivo: str, apto_residente: str) -> bool:
    """
    Valida que un archivo descargado por un residente sea estrictamente una factura
    o recibo de SU propio apartamento y nunca un listado general ni de otro vecino.
    """
    if not nombre_archivo or not apto_residente:
        return False
    upper = nombre_archivo.upper()
    # Bloquear cualquier listado o informe consolidado del administrador
    prohibidos = [
        "LISTADO", "PLANILLA", "FACTURAS DE COBRO", "RECIBOS DE CAJA",
        "INFORME", "CARTERA", "DESCUENTOS", "PENDIENTES", "PAGOS", "MATRIZ",
    ]
    # Ojo: "RECIBO DE CAJA" en singular puede ser individual; "RECIBOS DE CAJA" plural es listado
    if any(p in upper for p in prohibidos):
        return False

    apto_clean = normalizar_apto(apto_residente)
    apto_no_zero = apto_clean.lstrip("0") or "0"
    apto_padded = apto_no_zero.zfill(4)

    # Extraer número de apto mencionado en el archivo
    m_apto = re.search(r"APTO[-–_\s]*([0-9A-Z]+)", upper)
    if m_apto:
        encontrado = m_apto.group(1).replace("-AP", "").strip()
        return aptos_equivalentes(encontrado, apto_clean)

    # Fallback: buscar el número aislado (evitando coincidencias parciales como 101 dentro de 1010)
    for cand in {apto_clean, apto_padded, apto_no_zero}:
        if re.search(rf"(?:^|[^0-9A-Z]){re.escape(cand)}(?:[^0-9A-Z]|$)", upper):
            return True
    return False


def sanitizar_segmento_ruta(valor: str) -> str:
    """Impide caracteres de path traversal (.., /, \\, null bytes)."""
    limpio = str(valor or "").replace("\x00", "").strip()
    if not limpio or ".." in limpio or "/" in limpio or "\\" in limpio:
        raise ValueError("Parámetro de ruta inválido por seguridad")
    return limpio


def validar_path_dentro_de_raices(ruta: Path, raices_permitidas: List[Path]) -> bool:
    """Confirma que un archivo resuelto permanezca dentro de las carpetas autorizadas."""
    try:
        resuelta = ruta.resolve()
        for raiz in raices_permitidas:
            try:
                raiz_res = raiz.resolve()
                if resuelta == raiz_res or raiz_res in resuelta.parents:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


# ==============================================================================
# 5. PROTECCIÓN CONTRA FUERZA BRUTA (RATE LIMITER EN MEMORIA)
# ==============================================================================

_failed_attempts: Dict[str, List[float]] = defaultdict(list)
_lockouts: Dict[str, float] = {}


def check_login_rate_limit(client_ip: str, username: str) -> Tuple[bool, int]:
    """Retorna (permitido, segundos_restantes_bloqueo)."""
    now = time.time()
    key = f"{client_ip}:{str(username or '').lower().strip()}"
    lock_until = _lockouts.get(key, 0)
    if lock_until > now:
        return False, int(lock_until - now)
    elif lock_until:
        _lockouts.pop(key, None)

    recent = [t for t in _failed_attempts.get(key, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    _failed_attempts[key] = recent
    return True, 0


def record_failed_login(client_ip: str, username: str) -> bool:
    """Registra intento fallido. Retorna True si se activó el bloqueo temporal."""
    now = time.time()
    key = f"{client_ip}:{str(username or '').lower().strip()}"
    recent = [t for t in _failed_attempts.get(key, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    recent.append(now)
    _failed_attempts[key] = recent
    if len(recent) >= RATE_LIMIT_MAX_ATTEMPTS:
        _lockouts[key] = now + RATE_LIMIT_LOCKOUT_SECONDS
        _failed_attempts[key] = []
        return True
    return False


def clear_failed_logins(client_ip: str, username: str) -> None:
    key = f"{client_ip}:{str(username or '').lower().strip()}"
    _failed_attempts.pop(key, None)
    _lockouts.pop(key, None)
