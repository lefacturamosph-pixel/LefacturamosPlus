#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
========================================================================================
LEFACTURAMOS PLUS - MÓDULO ESPECIALIZADO DE LECTURA Y CONCILIACIÓN DE EXTRACTOS BANCARIOS
                    Y GENERACIÓN AUTOMÁTICA DE PLANILLA.XLSM / .XLSX
========================================================================================
Lee movimientos bancarios y extractos de cualquier banco de Colombia (Bancolombia,
Davivienda, Banco de Bogotá, Banco de Occidente, AV Villas, BBVA, Banco Caja Social,
Banco Popular, Scotiabank Colpatria, Itaú, Agrario, Nequi, Daviplata, Nu, Lulo,
convenios de recaudo, etc.) en formato:
  - Excel moderno (.xlsx, .xlsm, .xltx)
  - Excel clásico (.xls) — incluyendo reportes HTML/TSV exportados como .xls
  - Texto estructurado (.csv, .txt)
  - Extracto bancario en PDF (.pdf) — con soporte para PDF con contraseña

Funciones principales:
1. Detección inteligente de banco, formato, columnas y abonos/créditos bancarios.
2. Filtrado automático de retiros/débitos y movimientos internos bancarios (GMF, intereses).
3. Cruce multinivel con el censo de propietarios y cartera DBPlus (DBF o JSON Master).
4. Semáforo de confianza:
   - 🟢 Alta (>= 85%): Apto identificado con certeza.
   - 🟡 Media (50% - 84%): Sugerencia con coincidencia parcial.
   - 🔴 Baja (< 50%): Pago no identificado (para asignación manual o recibo adicional).
5. Generación automática de la Planilla Oficial de Pagos:
   - PLANILLA.xlsm (preservando las macros VBA originales y hojas Resultado / NOV_PLAN)
   - PLANILLA PARA ENTRADA DE PAGOS -{cod}- {EDIFICIO} {MES} DE {ANIO}.xlsx
   - Modo llenado sobre una planilla vacía del mes cargada por el usuario.
6. Imputación contable conforme a la Ley 675 / DBPlus y escritor binario puro dBASE III (.DBF):
   - BASEPAG.DBF, BASEPAG1.DBF, BASEPAG2.DBF, BASERC.DBF, BASELRC.DBF
7. Generación de informe de conciliación bancaria en Excel (.xlsx).
"""

import os
import io
import re
import csv
import json
import copy
import struct
import datetime
import unicodedata
from html.parser import HTMLParser
from typing import Dict, List, Any, Optional, Tuple

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


MESES_ES = [
    "ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO",
    "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"
]

MESES_ABREV_MAP = {
    "ENE": 1, "JAN": 1, "ENERO": 1,
    "FEB": 2, "FEBRERO": 2,
    "MAR": 3, "MARZO": 3,
    "ABR": 4, "APR": 4, "ABRIL": 4,
    "MAY": 5, "MAYO": 5,
    "JUN": 6, "JUNIO": 6,
    "JUL": 7, "JULIO": 7,
    "AGO": 8, "AUG": 8, "AGOSTO": 8,
    "SEP": 9, "SEPT": 9, "SEPTIEMBRE": 9,
    "OCT": 10, "OCTUBRE": 10,
    "NOV": 11, "NOVIEMBRE": 11,
    "DIC": 12, "DEC": 12, "DICIEMBRE": 12,
}

# ==============================================================================
# CONVERSOR DE NÚMEROS A LETRAS EN PESOS (VALETRAS)
# ==============================================================================
UNIDADES_LETRAS = [
    "", "UN", "DOS", "TRES", "CUATRO", "CINCO", "SEIS", "SIETE", "OCHO", "NUEVE",
    "DIEZ", "ONCE", "DOCE", "TRECE", "CATORCE", "QUINCE", "DIECISEIS", "DIECISIETE",
    "DIECIOCHO", "DIECINUEVE", "VEINTE"
]
DECENAS_LETRAS = [
    "", "DIEZ", "VEINTE", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA", "NOVENTA"
]
CENTENAS_LETRAS = [
    "", "CIENTO", "DOSCIENTOS", "TRESCIENTOS", "CUATROCIENTOS", "QUINIENTOS",
    "SEISCIENTOS", "SETECIENTOS", "OCHOCIENTOS", "NOVECIENTOS"
]


def numero_a_letras(n: int) -> str:
    """Convierte un entero a palabras en español para VALETRAS en los recibos de caja."""
    if n == 0:
        return "CERO PESOS M/CTE"
    if n < 0:
        return "MENOS " + numero_a_letras(abs(n))

    def _bloque(num: int) -> str:
        if num == 100:
            return "CIEN"
        res = []
        c = num // 100
        d = (num % 100) // 10
        u = num % 10

        if c > 0:
            res.append(CENTENAS_LETRAS[c])
        if d == 1:
            res.append(UNIDADES_LETRAS[10 + u])
        elif d == 2:
            if u == 0:
                res.append("VEINTE")
            else:
                res.append(f"VEINTI{UNIDADES_LETRAS[u]}")
        else:
            if d > 0:
                res.append(DECENAS_LETRAS[d])
            if u > 0:
                if d > 0:
                    res.append("Y")
                res.append(UNIDADES_LETRAS[u])
        return " ".join([r for r in res if r])

    partes = []
    millones = n // 1000000
    resto_millones = n % 1000000
    miles = resto_millones // 1000
    unidades = resto_millones % 1000

    if millones > 0:
        if millones == 1:
            partes.append("UN MILLON")
        else:
            partes.append(f"{_bloque(millones)} MILLONES")

    if miles > 0:
        if miles == 1:
            partes.append("UN MIL")
        else:
            partes.append(f"{_bloque(miles)} MIL")

    if unidades > 0:
        partes.append(_bloque(unidades))

    texto = " ".join(partes).strip() + " PESOS M/CTE"
    return texto[:75]  # Límite campo VALETRAS DBF


# ==============================================================================
# UTILIDADES DE NORMALIZACIÓN
# ==============================================================================
def quitar_tildes(texto: str) -> str:
    """Normaliza un texto a ASCII en mayúsculas sin tildes ni diacríticos."""
    if not texto:
        return ""
    s = unicodedata.normalize("NFKD", str(texto))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.upper().strip()


def limpiar_valor_moneda(val: Any) -> float:
    """
    Convierte cadenas monetarias colombianas o internacionales a float.
    Soporta: '$ 450.000', '450.000,00', '450,000.00', '(150.000)', '150.000-', '-85,200.50'.
    """
    if val is None:
        return 0.0
    if isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)

    s = str(val).strip()
    if not s:
        return 0.0

    negativo = False
    if s.startswith("(") and s.endswith(")"):
        negativo = True
        s = s[1:-1].strip()
    if s.endswith("-"):
        negativo = True
        s = s[:-1].strip()
    if s.startswith("-"):
        negativo = True
        s = s[1:].strip()
    if s.startswith("+"):
        s = s[1:].strip()

    s = s.replace("$", "").replace("COP", "").replace("cop", "").replace(" ", "").replace("\xa0", "")
    # Remover letras residuales (ej. 'CR', 'DB')
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return 0.0

    # Manejar formatos 1.250.000,00 vs 1,250,000.00 vs 1.250.000 vs 1,250,000
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            # 1.250.000,00 -> español
            s = s.replace(".", "").replace(",", ".")
        else:
            # 1,250,000.00 -> inglés
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[-1]) in (1, 2):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2:
            # 1.250.000 -> miles con punto
            s = s.replace(".", "")
        elif len(parts) == 2 and len(parts[-1]) == 3 and len(parts[0]) >= 1:
            # En Colombia '450.000' casi siempre es 450000 (miles)
            s = s.replace(".", "")

    try:
        num = float(s)
        return -abs(num) if negativo else num
    except Exception:
        digits = re.findall(r"\d+(?:\.\d+)?", s)
        if not digits:
            return 0.0
        num = float(digits[0])
        return -abs(num) if negativo else num


def normalizar_coeficiente(val: Any) -> float:
    """Convierte '2.588%' o 2.588 a float."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace("%", "").replace(",", ".").strip()
    try:
        return float(s)
    except Exception:
        return 0.0


def normalizar_unidad_dbplus(u: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normaliza un registro de unidad para que funcione de manera idéntica tanto
    cuando proviene de DBF (C:\\dbplus\\XXXX) como de JSON Master en Render Cloud.
    """
    apto = str(u.get("apto") or u.get("unidad") or "").strip()
    bloq = str(u.get("bloq") or u.get("bloque") or "00").strip() or "00"
    nom_raw = str(u.get("nom") or u.get("propietario") or "").strip()
    nominq_raw = str(u.get("nominq") or u.get("inquilino") or "").strip()
    # En MMxxxx.DBF, NOM tiene máximo 30 caracteres: a veces NOMINQ es continuación del apellido
    # (ej. 'SALAMANCA MUÑ' + 'OZ' o 'Carrasca' + 'l') y otras veces es el inquilino/arrendatario real.
    nom_completo = nom_raw
    nominq_efectivo = nominq_raw
    if nom_raw and nominq_raw:
        if len(nom_raw) >= 27 and len(nominq_raw) <= 6 and " " not in nominq_raw and not nom_raw.endswith("-"):
            nom_completo = f"{nom_raw}{nominq_raw}".strip()
            nominq_efectivo = ""
    prop = nom_completo.rstrip(" -").strip() or nom_raw
    cc = str(u.get("cc") or u.get("cc_nit") or "").strip()
    clave_mm = str(u.get("clave") or "").strip()
    refer_mm = str(u.get("refer") or "").strip()
    email = str(u.get("email") or "").strip()
    fac = u.get("fac") or ""

    coef = u.get("coefNum")
    if coef is None:
        coef = normalizar_coeficiente(u.get("coeficiente") or u.get("coef") or 0.0)
    else:
        coef = float(coef or 0.0)

    admon = limpiar_valor_moneda(u.get("actual") if u.get("actual") is not None else u.get("admon"))
    pend = limpiar_valor_moneda(u.get("pend") if u.get("pend") is not None else u.get("saldoPendienteNum"))
    interes = limpiar_valor_moneda(u.get("interes"))
    if interes == 0 and (u.get("inta") or u.get("intp")):
        interes = limpiar_valor_moneda(u.get("inta")) + limpiar_valor_moneda(u.get("intp"))
    otros = limpiar_valor_moneda(u.get("otros"))
    if otros == 0 and (u.get("otrosa") or u.get("otrosp")):
        otros = limpiar_valor_moneda(u.get("otrosa")) + limpiar_valor_moneda(u.get("otrosp"))
    extra = limpiar_valor_moneda(u.get("extra"))
    if extra == 0 and (u.get("extraa") or u.get("extrap")):
        extra = limpiar_valor_moneda(u.get("extraa")) + limpiar_valor_moneda(u.get("extrap"))
    multa = limpiar_valor_moneda(u.get("multa"))
    if multa == 0 and (u.get("multaa") or u.get("multap")):
        multa = limpiar_valor_moneda(u.get("multaa")) + limpiar_valor_moneda(u.get("multap"))
    ser_pub = limpiar_valor_moneda(u.get("ser_pub"))
    if ser_pub == 0 and (u.get("serpua") or u.get("serpup")):
        ser_pub = limpiar_valor_moneda(u.get("serpua")) + limpiar_valor_moneda(u.get("serpup"))
    ser_serv = limpiar_valor_moneda(u.get("ser_serv"))
    if ser_serv == 0 and (u.get("servia") or u.get("servip")):
        ser_serv = limpiar_valor_moneda(u.get("servia")) + limpiar_valor_moneda(u.get("servip"))
    notas_dc = limpiar_valor_moneda(u.get("notas_dc"))
    if notas_dc == 0 and (u.get("ndnca") or u.get("ndncp")):
        notas_dc = limpiar_valor_moneda(u.get("ndnca")) + limpiar_valor_moneda(u.get("ndncp"))
    valdesc = limpiar_valor_moneda(u.get("valdescNum") if u.get("valdescNum") is not None else u.get("valdesc"))

    total_final = None
    for key in ("totalFinal", "totalNum", "totalPagar", "valorFacturado"):
        if u.get(key) is not None and str(u.get(key)).strip() != "":
            total_final = limpiar_valor_moneda(u.get(key))
            break
    if total_final is None:
        total_final = admon + pend + interes + otros + extra + multa + ser_pub + ser_serv + notas_dc - valdesc

    return {
        "apto": apto,
        "unidad": apto,
        "bloq": bloq,
        "bloque": bloq,
        "fac": fac,
        "coefNum": round(coef, 4),
        "propietario": prop,
        "nom": prop,
        "nominq": nominq_efectivo,
        "inquilino": nominq_efectivo,
        "cc": cc,
        "cc_nit": cc,
        "clave": clave_mm,
        "refer": refer_mm,
        "email": email,
        "actual": admon,
        "admon": admon,
        "pend": pend,
        "interes": interes,
        "otros": otros,
        "extra": extra,
        "multa": multa,
        "ser_pub": ser_pub,
        "ser_serv": ser_serv,
        "notas_dc": notas_dc,
        "valdesc": valdesc,
        "totalFinal": total_final,
        "totalPagar": f"${total_final:,.0f}".replace(",", "."),
    }


def normalizar_fecha(val: Any, default_year: Optional[int] = None) -> Tuple[str, str, str]:
    """
    Retorna (año, mes, dia) en formato string ('2026', '8', '19').
    Soporta datetime/date, YYYY-MM-DD, DD/MM/YYYY, YYYY/MM/DD, DD-MMM-YYYY, DD/MM y serial Excel.
    """
    now = datetime.datetime.now()
    yr_def = default_year or now.year

    if isinstance(val, (datetime.datetime, datetime.date)):
        return (str(val.year), str(val.month), str(val.day))

    # Serial de fecha Excel (rango razonable 2000-2040 -> 36526..51500)
    if isinstance(val, (int, float)) and 36000 <= val <= 55000:
        try:
            dt = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=int(val))
            return (str(dt.year), str(dt.month), str(dt.day))
        except Exception:
            pass

    s = quitar_tildes(str(val or ""))
    if not s:
        return (str(yr_def), str(now.month), str(now.day))

    # 1. YYYY-MM-DD o YYYY/MM/DD o YYYY.MM.DD
    m1 = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", s)
    if m1:
        y, mo, d = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return (str(y), str(mo), str(d))

    # 2. YYYYMMDD compacto (ej. Bancolombia CSV: 20261105)
    m_comp = re.search(r"\b(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\b", s)
    if m_comp:
        return (m_comp.group(1), str(int(m_comp.group(2))), str(int(m_comp.group(3))))

    # 3. DD-MMM-YYYY o DD MMM YYYY o DD/MMM/YY (ej. 15-NOV-2026, 03 ENE 26)
    m_txt = re.search(r"\b(\d{1,2})[-/.\s]+([A-Z]{3,10})[-/.\s]+(\d{2,4})\b", s)
    if m_txt and m_txt.group(2) in MESES_ABREV_MAP:
        d = int(m_txt.group(1))
        mo = MESES_ABREV_MAP[m_txt.group(2)]
        y = m_txt.group(3)
        if len(y) == 2:
            y = f"20{y}"
        return (y, str(mo), str(d))

    # 4. DD/MM/YYYY o DD-MM-YYYY o DD/MM/YY
    m2 = re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b", s)
    if m2:
        p1, p2, y = int(m2.group(1)), int(m2.group(2)), m2.group(3)
        if len(y) == 2:
            y = f"20{y}"
        # Si p2 > 12, vino MM/DD/YYYY
        if p2 > 12 and p1 <= 12:
            mo, d = p1, p2
        else:
            d, mo = p1, p2
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return (y, str(mo), str(d))

    # 5. DD/MM o DD-MMM (típico en extractos PDF Bancolombia: "16/11" o "16 NOV")
    m_short_num = re.search(r"\b(\d{1,2})[/\-](\d{1,2})\b", s)
    if m_short_num:
        d, mo = int(m_short_num.group(1)), int(m_short_num.group(2))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return (str(yr_def), str(mo), str(d))

    m_short_txt = re.search(r"\b(\d{1,2})[-/.\s]+([A-Z]{3,10})\b", s)
    if m_short_txt and m_short_txt.group(2) in MESES_ABREV_MAP:
        d = int(m_short_txt.group(1))
        mo = MESES_ABREV_MAP[m_short_txt.group(2)]
        if 1 <= d <= 31:
            return (str(yr_def), str(mo), str(d))

    return (str(yr_def), str(now.month), str(now.day))


def _tiene_patron_fecha(val: Any) -> bool:
    """Verifica si una celda parece contener una fecha real."""
    if isinstance(val, (datetime.datetime, datetime.date)):
        return True
    if isinstance(val, (int, float)) and 36000 <= val <= 55000:
        return True
    s = quitar_tildes(str(val or ""))
    if not s or len(s) > 40:
        return False
    if re.search(r"\b20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}\b", s):
        return True
    if re.search(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b", s):
        return True
    if re.search(r"\b20\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\b", s):
        return True
    if re.search(r"\b\d{1,2}[-/.\s]+(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|SEPT|OCT|NOV|DIC|JAN|APR|AUG|DEC)\b", s):
        return True
    if re.match(r"^\d{1,2}/\d{1,2}$", s):
        return True
    return False


# ==============================================================================
# ESCRITOR BINARIO PURO DBASE III / FOXPRO (.DBF)
# ==============================================================================
def escribir_dbf_puro(ruta_archivo: str, campos: List[Tuple[str, str, int, int]], registros: List[Dict[str, Any]]):
    """
    Escribe un archivo DBF binario estándar dBASE III sin librerías externas.
    campos: lista de tuplas (nombre, tipo, longitud, decimales)
    """
    os.makedirs(os.path.dirname(os.path.abspath(ruta_archivo)), exist_ok=True)

    now = datetime.datetime.now()
    num_records = len(registros)
    header_len = 32 + (len(campos) * 32) + 1
    record_len = 1 + sum(flen for _, _, flen, _ in campos)

    with open(ruta_archivo, "wb") as f:
        f.write(struct.pack(
            "<BBBBIHH20s",
            0x03,
            now.year - 2000 if now.year >= 2000 else now.year - 1900,
            now.month,
            now.day,
            num_records,
            header_len,
            record_len,
            b"\x00" * 20
        ))

        for fname, ftype, flen, fdec in campos:
            fname_bytes = fname.encode("latin1", errors="ignore")[:10].ljust(11, b"\x00")
            ftype_byte = ftype.encode("ascii")[:1]
            f.write(struct.pack(
                "<11scIBB14s",
                fname_bytes,
                ftype_byte,
                0,
                flen,
                fdec,
                b"\x00" * 14
            ))

        f.write(b"\x0D")

        for r in registros:
            f.write(b"\x20")
            for fname, ftype, flen, fdec in campos:
                val = r.get(fname, "")
                if ftype == "N":
                    if val is None or val == "":
                        val_str = "0".rjust(flen)
                    else:
                        try:
                            if fdec > 0:
                                val_str = f"{float(val):.{fdec}f}".rjust(flen)
                            else:
                                val_str = str(int(round(float(val)))).rjust(flen)
                        except Exception:
                            val_str = "0".rjust(flen)
                    if len(val_str) > flen:
                        val_str = val_str[-flen:]
                    f.write(val_str.encode("latin1", errors="ignore"))
                elif ftype == "C":
                    val_str = str(val if val is not None else "").strip()
                    val_bytes = val_str.encode("latin1", errors="replace")[:flen].ljust(flen, b" ")
                    f.write(val_bytes)
                elif ftype == "D":
                    val_str = str(val if val is not None else "").replace("-", "").replace("/", "").strip()[:8].ljust(8, b" ")
                    f.write(val_str.encode("ascii", errors="ignore"))
                else:
                    val_str = str(val if val is not None else "")[:flen].ljust(flen, b" ")
                    f.write(val_str.encode("latin1", errors="ignore"))

        f.write(b"\x1A")


# Definición exacta de los esquemas de campos DBPlus
CAMPOS_BASEPAG = [
    ("CODIGO", "C", 4, 0),
    ("COD", "C", 2, 0),
    ("BLOQ", "C", 2, 0),
    ("APTO", "C", 4, 0),
    ("CLAVE", "C", 8, 0),
    ("FAC", "N", 6, 0),
    ("AA", "C", 4, 0),
    ("MESPAG", "C", 2, 0),
    ("DIAPAG", "C", 2, 0),
    ("VALOR", "N", 10, 0),
    ("TOTAL", "N", 10, 0),
    ("IDENT", "C", 1, 0),
    ("ADMONPAG", "N", 10, 0),
    ("INTERPAG", "N", 10, 0),
    ("OTROSPAG", "N", 10, 0),
    ("EXTRAPAG", "N", 10, 0),
    ("MULTAPAG", "N", 10, 0),
    ("SERPUPAG", "N", 10, 0),
    ("SERVIPAG", "N", 10, 0),
    ("NDNCPAG", "N", 10, 0),
    ("INT", "N", 8, 0),
    ("DIAS", "N", 3, 0),
    ("NOMURBAN", "C", 45, 0),
    ("MESTITULO", "C", 20, 0)
]

CAMPOS_BASERC = [
    ("CODIGO", "C", 4, 0),
    ("COD", "C", 2, 0),
    ("BLOQ", "C", 2, 0),
    ("APTO", "C", 4, 0),
    ("CLAVE", "C", 8, 0),
    ("FAC", "N", 6, 0),
    ("AA", "N", 5, 0),
    ("MESPAG", "N", 3, 0),
    ("DIAPAG", "N", 3, 0),
    ("PAGO", "N", 10, 0),
    ("CONCEPTO", "C", 60, 0),
    ("IDENT", "C", 1, 0),
    ("NUMRECI", "N", 6, 0),
    ("NOM", "C", 30, 0),
    ("DIREC", "C", 50, 0),
    ("EMAIL", "C", 60, 0),
    ("EMAIL1", "C", 60, 0),
    ("EMAIL2", "C", 60, 0),
    ("VALETRAS", "C", 75, 0),
    ("DIRAPTO", "C", 30, 0),
    ("NOMURBAN", "C", 55, 0),
    ("NITURBAN", "C", 11, 0),
    ("BANCO", "C", 23, 0),
    ("EMAILURBAN", "C", 60, 0),
    ("TEL", "N", 12, 0),
    ("TIPO", "C", 10, 0)
]

CAMPOS_BASELRC = [
    ("CODIGO", "C", 4, 0),
    ("COD", "C", 2, 0),
    ("BLOQ", "C", 2, 0),
    ("APTO", "C", 4, 0),
    ("CLAVE", "C", 8, 0),
    ("FAC", "N", 6, 0),
    ("AA", "N", 5, 0),
    ("MESPAG", "N", 3, 0),
    ("DIAPAG", "N", 3, 0),
    ("PAGO", "N", 10, 0),
    ("CONCEPTO", "C", 30, 0),
    ("IDENT", "C", 1, 0),
    ("NUMRECI", "N", 6, 0),
    ("NOMURBAN", "C", 55, 0),
    ("NOM", "C", 30, 0),
    ("DIRAPTO", "C", 30, 0),
    ("EMAIL", "C", 60, 0),
    ("EMAIL1", "C", 60, 0),
    ("EMAIL2", "C", 60, 0),
    ("MESTITULO", "C", 20, 0),
    ("TIPO", "C", 10, 0)
]


# ==============================================================================
# PARSER DE TABLAS HTML (PARA REPORTES .XLS DE BANCOS COLOMBIANOS EN HTML)
# ==============================================================================
class _HTMLTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: List[List[str]] = []
        self._in_cell = False
        self._cur_row: List[str] = []
        self._cur_cell: List[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self._cur_row = []
        elif t in ("td", "th"):
            self._in_cell = True
            self._cur_cell = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._cur_row.append(" ".join("".join(self._cur_cell).split()))
            self._in_cell = False
        elif t == "tr" and self._cur_row:
            if any(c.strip() for c in self._cur_row):
                self.rows.append(self._cur_row)
            self._cur_row = []

    def handle_data(self, data):
        if self._in_cell:
            self._cur_cell.append(data)


# ==============================================================================
# DETECTOR DE BANCO Y FILTROS DE MOVIMIENTOS NO-COPROPIETARIOS
# ==============================================================================
BANCOS_PATRONES = [
    ("Bancolombia", ["BANCOLOMBIA", "SUCURSAL VIRTUAL EMPRESAS", "CORRESPONSAL BANCOLOMBIA"]),
    ("Davivienda", ["DAVIVIENDA", "DAVIPLATA"]),
    ("Banco de Bogotá", ["BANCO DE BOGOTA", "BANCO BOGOTA", "AVAL BOGOTA"]),
    ("Banco de Occidente", ["BANCO DE OCCIDENTE", "OCCIDENTE"]),
    ("Banco AV Villas", ["AV VILLAS", "AVVILLAS", "AV-VILLAS"]),
    ("BBVA Colombia", ["BBVA", "BANCO BILBAO"]),
    ("Banco Caja Social", ["CAJA SOCIAL", "BCSC"]),
    ("Banco Popular", ["BANCO POPULAR"]),
    ("Scotiabank Colpatria", ["COLPATRIA", "SCOTIABANK"]),
    ("Banco Itaú", ["ITAU", "CORPBANCA"]),
    ("Banco Agrario", ["BANCO AGRARIO"]),
    ("Banco Falabella", ["FALABELLA"]),
    ("Banco Pichincha", ["PICHINCHA"]),
    ("Banco Santander", ["SANTANDER"]),
    ("Nequi", ["NEQUI"]),
    ("Nu Colombia", ["NU COLOMBIA", "NUBANK"]),
    ("Lulo Bank", ["LULO BANK"]),
]

PATRONES_RUIDO_BANCO = [
    "SALDO ANTERIOR", "SALDO INICIAL", "SALDO FINAL", "SALDO DISPONIBLE",
    "SALDO TOTAL", "SALDO EN CANJE", "TOTAL CREDITOS", "TOTAL ABONOS",
    "TOTAL DEBITOS", "TOTAL MOVIMIENTOS", "TOTAL CONSIGNACIONES", "SUBTOTAL",
    "ABONO INTERESES AHORROS", "ABONO INTERESES", "INTERESES AHORROS",
    "RENDIMIENTOS FINANCIEROS", "RENDIMIENTO FINANCIERO", "PAGO INTERESES CUENTA",
    "DEVOLUCION GMF", "DEVOLUCION 4X1000", "DEVOLUCION COMISION", "DEVOLUCION IVA",
    "REVERSION COMISION", "AJUSTE INTERES", "RESUMEN DEL MES", "RESUMEN DE CUENTA",
]

PATRONES_DEBITO_TEXTO = [
    "IMPTO GOBIERNO", "4X1000", "GMF ", "GRAVAMEN MOVIMIENTO",
    "COMISION ", "COBRO COMISION", "CUOTA DE MANEJO", "IVA COMISION",
    "RETIRO ", "CHEQUE PAGADO", "PAGO A PROVEEDOR", "PAGO NOMINA",
    "COMPRA EN ", "COMPRA POS", "DEBITO AUTOMATICO", "PAGO SERVICIO PUBLICO",
    "TRANSFERENCIA ENVIADA", "TRASLADO ENVIADO", "CARGO POR ", "PAGO IMPUESTO",
    "PAGO SEGURIDAD SOCIAL", "PAGO PILA", "EGRESO ",
]


def detectar_banco_en_texto(muestra_texto: str, nombre_archivo: str = "") -> str:
    txt = quitar_tildes(f"{nombre_archivo} {muestra_texto}")
    for banco, pats in BANCOS_PATRONES:
        if any(p in txt for p in pats):
            return banco
    return "Extracto Bancario (Genérico)"


def es_fila_ruido_o_resumen(texto_upper: str) -> bool:
    if not texto_upper:
        return False
    t = quitar_tildes(texto_upper)
    for pat in PATRONES_RUIDO_BANCO:
        if pat in t:
            return True
    if t.strip() in ("TOTAL", "TOTALES", "SUBTOTAL", "SALDO", "CREDITOS", "ABONOS"):
        return True
    return False


def es_descripcion_debito(texto_upper: str) -> bool:
    t = quitar_tildes(texto_upper)
    # Si explícitamente indica abono/consignación/recaudo entrante, NO es débito
    if any(k in t for k in ("ABONO ", "CONSIGNACION", "RECAUDO", "TRANSFERENCIA RECIBIDA", "PAGO RECIBIDO", "DEPOSITO", "CREDITO", "INGRESO")):
        return False
    return any(pat in t for pat in PATRONES_DEBITO_TEXTO)


# ==============================================================================
# LECTOR DE PDF BANCARIO (PDFPLUMBER -> PYMUPDF -> PYPDF)
# ==============================================================================
def _extraer_transacciones_pdf(
    archivo_bytes: bytes,
    nombre_archivo: str,
    pdf_password: str = ""
) -> Tuple[List[Dict[str, Any]], str, int]:
    """
    Extrae transacciones de abono/crédito de un extracto bancario en PDF.
    Soporta pdfplumber (tablas + líneas), PyMuPDF (fitz) y pypdf.
    Retorna (transacciones, banco_detectado, descartados_banco).
    """
    lineas_texto: List[str] = []
    filas_tablas: List[List[Any]] = []
    texto_cabecera = ""

    # 1. Intentar pdfplumber (mejor para tablas estructuradas de bancos)
    extracted = False
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(io.BytesIO(archivo_bytes), password=pdf_password or None) as pdf:
            for idx_p, page in enumerate(pdf.pages):
                txt = page.extract_text() or ""
                if idx_p == 0:
                    texto_cabecera = txt[:3000]
                for ln in txt.splitlines():
                    if ln.strip():
                        lineas_texto.append(ln.strip())
                try:
                    tables = page.extract_tables() or []
                    for tbl in tables:
                        for row in tbl:
                            if row and any(c and str(c).strip() for c in row):
                                filas_tablas.append([str(c or "").replace("\n", " ").strip() for c in row])
                except Exception:
                    pass
        extracted = True
    except ImportError:
        pass
    except Exception as ex:
        err_s = str(ex).lower()
        if "password" in err_s or "encrypt" in err_s or "decrypt" in err_s:
            raise ValueError("El PDF está protegido con contraseña. Ingresa la clave del extracto bancario e intenta de nuevo.")

    # 2. Fallback: PyMuPDF (pymupdf / fitz)
    if not extracted:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            try:
                import fitz  # type: ignore
            except ImportError:
                fitz = None

        if fitz is not None:
            try:
                doc = fitz.open(stream=archivo_bytes, filetype="pdf")
                if doc.is_encrypted:
                    if not pdf_password or not doc.authenticate(pdf_password):
                        raise ValueError("El PDF está protegido con contraseña. Ingresa la clave del extracto bancario e intenta de nuevo.")
                for idx_p, page in enumerate(doc):
                    txt = page.get_text("text") or ""
                    if idx_p == 0:
                        texto_cabecera = txt[:3000]
                    for ln in txt.splitlines():
                        if ln.strip():
                            lineas_texto.append(ln.strip())
                doc.close()
                extracted = True
            except ValueError:
                raise
            except Exception:
                pass

    # 3. Fallback: pypdf (100% Python puro)
    if not extracted:
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(io.BytesIO(archivo_bytes))
            if reader.is_encrypted:
                ok = False
                if pdf_password:
                    try:
                        ok = bool(reader.decrypt(pdf_password))
                    except Exception:
                        ok = False
                else:
                    try:
                        ok = bool(reader.decrypt(""))
                    except Exception:
                        ok = False
                if not ok:
                    raise ValueError("El PDF está protegido con contraseña. Ingresa la clave del extracto bancario e intenta de nuevo.")
            for idx_p, page in enumerate(reader.pages):
                txt = page.extract_text() or ""
                if idx_p == 0:
                    texto_cabecera = txt[:3000]
                for ln in txt.splitlines():
                    if ln.strip():
                        lineas_texto.append(ln.strip())
            extracted = True
        except ValueError:
            raise
        except ImportError:
            raise ValueError("No hay lector PDF instalado en el servidor (instala pypdf o pdfplumber).")
        except Exception as ex:
            raise ValueError(f"Error leyendo archivo PDF: {ex}")

    banco_detectado = detectar_banco_en_texto(texto_cabecera, nombre_archivo)

    # Detectar año de referencia en el encabezado del PDF (ej. "PERIODO: NOVIEMBRE DE 2026", "2026/11")
    default_year = datetime.datetime.now().year
    m_yr = re.search(r"\b(202[0-9])\b", texto_cabecera)
    if m_yr:
        default_year = int(m_yr.group(1))

    # Si pdfplumber extrajo una tabla bancaria limpia con encabezados, procesarla con el motor tabular
    if len(filas_tablas) >= 3:
        txs_tbl, desc_tbl = _procesar_filas_tabulares(filas_tablas, default_year=default_year)
        if txs_tbl:
            return txs_tbl, banco_detectado, desc_tbl

    # Procesar línea por línea (ideal para extractos Bancolombia, Davivienda, Bogotá, AV Villas, etc.)
    transacciones: List[Dict[str, Any]] = []
    descartados = 0
    saldo_anterior: Optional[float] = None

    # Patrón de fecha al inicio de línea: DD/MM/YYYY, YYYY/MM/DD, YYYY-MM-DD, DD/MM, DD-MMM-YYYY, DD MMM
    patron_fecha_inicio = re.compile(
        r"^\s*((?:20\d{2}[-/.]\d{1,2}[-/.]\d{1,2})|(?:\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})|(?:\d{1,2}[-/.\s]+(?:ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|SEPT|OCT|NOV|DIC|JAN|APR|AUG|DEC)(?:[-/.\s]+\d{2,4})?)|(?:\d{1,2}/\d{1,2}))\b\s+(.*)$",
        re.IGNORECASE
    )
    # Patrón de montos monetarios al final de la línea (ej. 450,000.00  15,450,000.00 o -120.000,00 o 450.000-)
    patron_monto = re.compile(r"(?:^|\s)(\(?[-+]?\$?\s*\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})?\)?-?)(?=\s|$)")

    for linea in lineas_texto:
        ln_up = quitar_tildes(linea)
        if "SALDO ANTERIOR" in ln_up or "SALDO INICIAL" in ln_up:
            montos_s = patron_monto.findall(linea)
            if montos_s:
                saldo_anterior = limpiar_valor_moneda(montos_s[-1])
            continue

        if es_fila_ruido_o_resumen(ln_up):
            descartados += 1
            continue

        m = patron_fecha_inicio.match(linea)
        if not m:
            continue

        fecha_raw = m.group(1).strip()
        resto = m.group(2).strip()

        # Encontrar montos con formato monetario (con decimales o separador de miles, o >= 4 dígitos al final)
        matches_m = list(patron_monto.finditer(resto))
        montos_candidatos = []
        for mm in matches_m:
            raw_tok = mm.group(1).strip()
            # Excluir años puros como 2026 o números pequeños sueltos en medio de la descripción
            solo_dig = re.sub(r"[^0-9]", "", raw_tok)
            tiene_formato = ("," in raw_tok or "." in raw_tok or "$" in raw_tok or "-" in raw_tok or "(" in raw_tok)
            if not solo_dig:
                continue
            if not tiene_formato and len(solo_dig) < 4:
                continue
            if not tiene_formato and len(solo_dig) == 4 and 2018 <= int(solo_dig) <= 2035:
                continue
            val_num = limpiar_valor_moneda(raw_tok)
            if val_num != 0:
                montos_candidatos.append((mm.start(), mm.end(), raw_tok, val_num))

        if not montos_candidatos:
            continue

        # Tomar los últimos 1 ó 2 montos a la derecha (Valor y opcionalmente Saldo)
        # Si hay 2 montos al final de la línea, normalmente el penúltimo es Valor y el último es Saldo
        if len(montos_candidatos) >= 2:
            # Verificar si el último está cerca del final de la línea
            val_cand = montos_candidatos[-2][3]
            saldo_cand = montos_candidatos[-1][3]
            pos_corte_desc = montos_candidatos[-2][0]

            # Validación con saldo acumulado si existe
            es_credito = True
            if val_cand < 0:
                es_credito = False
            elif saldo_anterior is not None and saldo_cand > 0:
                delta = saldo_cand - saldo_anterior
                # Si el saldo bajó en exactamente abs(val_cand), era un débito!
                if abs(delta + abs(val_cand)) < max(5.0, abs(val_cand) * 0.002):
                    es_credito = False
                elif abs(delta - abs(val_cand)) < max(5.0, abs(val_cand) * 0.002):
                    es_credito = True

            if saldo_cand > 0:
                saldo_anterior = saldo_cand

            valor = val_cand
        else:
            val_cand = montos_candidatos[-1][3]
            pos_corte_desc = montos_candidatos[-1][0]
            es_credito = val_cand > 0
            valor = val_cand

        desc_raw = resto[:pos_corte_desc].strip(" -|:\t")
        if not desc_raw:
            desc_raw = resto

        if not es_credito or valor <= 0:
            descartados += 1
            continue

        if es_fila_ruido_o_resumen(desc_raw) or es_descripcion_debito(desc_raw):
            descartados += 1
            continue

        aa, mes, dia = normalizar_fecha(fecha_raw, default_year=default_year)
        fecha_str = f"{aa}-{int(mes):02d}-{int(dia):02d}"

        # Separar Referencia 1 y Referencia 2 del texto del PDF (etiquetadas o numéricas)
        m_ref1 = re.search(r"(?:REF(?:ERENCIA)?\s*1|REF1)\s*[:#\-]?\s*([A-Z0-9\-]{2,20})", desc_raw, flags=re.I)
        m_ref2 = re.search(r"(?:REF(?:ERENCIA)?\s*2|REF2)\s*[:#\-]?\s*([A-Z0-9\-]{2,20})", desc_raw, flags=re.I)
        refs_num = re.findall(r"\b\d{4,14}\b", desc_raw)
        ref1_val = m_ref1.group(1).strip() if m_ref1 else (refs_num[0] if len(refs_num) >= 1 else "")
        ref2_val = m_ref2.group(1).strip() if m_ref2 else (refs_num[1] if len(refs_num) >= 2 else "")
        ref_str = " | ".join(p for p in (ref1_val, ref2_val) if p)

        transacciones.append({
            "fecha": fecha_str,
            "aa": aa,
            "mes": mes,
            "dia": dia,
            "descripcion": desc_raw,
            "referencia": ref_str,
            "referencia1": ref1_val,
            "referencia2": ref2_val,
            "texto_completo": quitar_tildes(f"{desc_raw} {ref1_val} {ref2_val}"),
            "valor": round(float(valor), 2),
            "valorFmt": f"${valor:,.0f}".replace(",", ".")
        })

    return transacciones, banco_detectado, descartados


# ==============================================================================
# MOTOR TABULAR INTELIGENTE (EXCEL .XLSX / .XLS / HTML-XLS / CSV / TXT)
# ==============================================================================
def _procesar_filas_tabulares(
    filas_raw: List[List[Any]],
    default_year: Optional[int] = None
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Detecta dinámicamente encabezados y columnas en cualquier tabla bancaria colombiana
    (Bancolombia, Davivienda, Bogotá, Occidente, AV Villas, BBVA, Caja Social, convenios).
    Retorna (transacciones, descartados_banco).
    """
    if not filas_raw:
        return [], 0

    idx_header = -1
    col_fecha = -1
    col_desc_list: List[int] = []
    col_ref_list: List[int] = []
    col_ref1 = -1
    col_ref2 = -1
    col_valor = -1
    col_credito = -1
    col_debito = -1
    col_naturaleza = -1

    keywords_fecha = ["fecha", "date", "fec", "fechatransaccion", "fechamovimiento", "fechapago", "fechacontable", "ftransaccion", "dia"]
    keywords_credito = ["credito", "creditos", "abono", "abonos", "deposito", "depositos", "entrada", "entradas", "valorcredito", "valorabono", "consignacion", "ingreso", "haber"]
    keywords_debito = ["debito", "debitos", "retiro", "retiros", "cargo", "cargos", "salida", "salidas", "valordebito", "egreso", "debe"]
    keywords_valor = ["valor", "monto", "importe", "valortransaccion", "valormovimiento", "valorpago", "valorrecaudo", "totalpago"]
    keywords_desc = ["descripcion", "concepto", "detalle", "movimiento", "transaccion", "tercero", "beneficiario", "ordenante", "nombre", "descrip", "observacion", "canal", "oficina", "sucursal"]
    keywords_ref = ["referencia", "ref", "ref1", "ref2", "referencia1", "referencia2", "documento", "doc", "comprobante", "aprobacion", "autorizacion", "nro", "numero", "cedula", "nit", "identificacion", "clave", "apto", "apartamento", "unidad"]
    keywords_nat = ["naturaleza", "tipomovimiento", "tipomov", "signo", "d/c", "dc", "crdb", "tipooperacion"]
    keywords_saldo = ["saldo", "balance"]

    for i, row in enumerate(filas_raw[:45]):
        row_str = [quitar_tildes(str(c or "")).lower() for c in row]
        c_fecha = -1
        c_cred = -1
        c_deb = -1
        c_val = -1
        c_nat = -1
        c_descs: List[int] = []
        c_refs: List[int] = []
        c_ref1 = -1
        c_ref2 = -1
        matches = 0

        for col_idx, text in enumerate(row_str):
            clean_t = re.sub(r"[^a-z0-9]", "", text)
            if not clean_t:
                continue
            # Ignorar columnas de saldo acumulado
            if any(k in clean_t for k in keywords_saldo) and "valor" not in clean_t:
                continue

            if c_fecha == -1 and any(k == clean_t or (len(k) >= 4 and k in clean_t) for k in keywords_fecha):
                c_fecha = col_idx
                matches += 1
            elif c_cred == -1 and any(k in clean_t for k in keywords_credito):
                c_cred = col_idx
                matches += 1
            elif c_deb == -1 and any(k in clean_t for k in keywords_debito):
                c_deb = col_idx
                matches += 1
            elif c_val == -1 and any(k in clean_t for k in keywords_valor):
                c_val = col_idx
                matches += 1
            elif c_nat == -1 and any(k == clean_t or (len(k) >= 4 and k in clean_t) for k in keywords_nat):
                c_nat = col_idx
                matches += 1
            elif any(k == clean_t or (len(k) >= 4 and k in clean_t) for k in keywords_desc):
                c_descs.append(col_idx)
                matches += 1
            elif any(k == clean_t or (len(k) >= 3 and k in clean_t) for k in keywords_ref):
                c_refs.append(col_idx)
                if c_ref1 == -1 and (clean_t in ("ref1", "referencia1", "referencia", "ref", "documento", "nrodocumento") or "referencia1" in clean_t or "ref1" in clean_t):
                    c_ref1 = col_idx
                elif c_ref2 == -1 and (clean_t in ("ref2", "referencia2", "referenciaadicional", "refadicional") or "referencia2" in clean_t or "ref2" in clean_t):
                    c_ref2 = col_idx
                matches += 1

        tiene_dinero = (c_cred != -1 or c_val != -1)
        if matches >= 2 and tiene_dinero:
            idx_header = i
            col_fecha = c_fecha
            col_credito = c_cred
            col_debito = c_deb
            col_valor = c_val
            col_naturaleza = c_nat
            col_desc_list = c_descs
            col_ref_list = c_refs
            col_ref1 = c_ref1
            col_ref2 = c_ref2
            break

    # Heurística de respaldo si no hubo fila de encabezados explícita
    if idx_header == -1:
        # Buscar primera fila con fecha y valor numérico
        for i, row in enumerate(filas_raw[:20]):
            date_cols = [c_i for c_i, cell in enumerate(row) if _tiene_patron_fecha(cell)]
            num_cols = [c_i for c_i, cell in enumerate(row) if limpiar_valor_moneda(cell) != 0 and not _tiene_patron_fecha(cell)]
            if date_cols and num_cols:
                idx_header = i - 1
                col_fecha = date_cols[0]
                col_valor = num_cols[0]
                col_desc_list = [c_i for c_i in range(len(row)) if c_i not in (col_fecha, col_valor)][:2]
                break

    if idx_header == -1 and filas_raw:
        idx_header = 0
        col_fecha = 0
        col_desc_list = [1] if len(filas_raw[0]) > 1 else [0]
        col_valor = 2 if len(filas_raw[0]) > 2 else 1
        col_ref_list = [3] if len(filas_raw[0]) > 3 else []

    transacciones: List[Dict[str, Any]] = []
    descartados = 0

    for row in filas_raw[idx_header + 1:]:
        if not row or not any(c is not None and str(c).strip() != "" for c in row):
            continue

        # Verificar texto completo de la fila para descartar totales/encabezados repetidos
        fila_txt = " ".join(str(c or "").strip() for c in row)
        if es_fila_ruido_o_resumen(fila_txt):
            descartados += 1
            continue

        # Determinar monto de abono/crédito
        valor = 0.0
        if col_credito != -1:
            raw_cred = row[col_credito] if col_credito < len(row) else 0
            valor = limpiar_valor_moneda(raw_cred)
            # Si había columna débito con valor > 0 y crédito == 0, descartar
            if valor <= 0:
                descartados += 1
                continue
        elif col_valor != -1:
            raw_val = row[col_valor] if col_valor < len(row) else 0
            valor = limpiar_valor_moneda(raw_val)
            # Revisar columna naturaleza (CR/ABONO vs DB/DEBITO)
            if col_naturaleza != -1 and col_naturaleza < len(row):
                nat_txt = quitar_tildes(str(row[col_naturaleza] or ""))
                if nat_txt in ("D", "DB", "DEB", "DEBITO", "RETIRO", "CARGO", "EGRESO", "SALIDA", "-"):
                    descartados += 1
                    continue
                if nat_txt in ("C", "CR", "CRED", "CREDITO", "ABONO", "INGRESO", "ENTRADA", "+"):
                    valor = abs(valor)

            # Si también hay columna débito y coincide con un retiro, descartar
            if col_debito != -1 and col_debito < len(row):
                val_deb = limpiar_valor_moneda(row[col_debito])
                if val_deb > 0 and valor <= 0:
                    descartados += 1
                    continue

            if valor <= 0:
                descartados += 1
                continue
        else:
            continue

        # Fecha
        raw_fecha = row[col_fecha] if col_fecha != -1 and col_fecha < len(row) else ""
        # Evitar filas basura que no tienen fecha si el archivo sí trae columna de fecha
        if col_fecha != -1 and str(raw_fecha or "").strip() == "" and len(transacciones) > 0:
            # Puede ser una fila de total al final
            descartados += 1
            continue

        aa, mes, dia = normalizar_fecha(raw_fecha, default_year=default_year)
        fecha_str = f"{aa}-{int(mes):02d}-{int(dia):02d}"

        # Recopilar todas las columnas descriptivas y de referencia
        desc_parts = []
        for cd in col_desc_list:
            if cd < len(row) and row[cd] is not None:
                s = str(row[cd]).strip()
                if s and s not in desc_parts:
                    desc_parts.append(s)

        def _clean_ref_cell(c_idx: int) -> str:
            if c_idx == -1 or c_idx >= len(row) or row[c_idx] is None:
                return ""
            sv = str(row[c_idx]).strip()
            if re.match(r"^\d+\.0$", sv):
                sv = sv[:-2]
            return sv

        ref1_val = _clean_ref_cell(col_ref1)
        ref2_val = _clean_ref_cell(col_ref2)
        ref_parts = []
        for rv in (ref1_val, ref2_val):
            if rv and rv not in ref_parts:
                ref_parts.append(rv)
        for cr in col_ref_list:
            sv = _clean_ref_cell(cr)
            if sv and sv not in ref_parts:
                ref_parts.append(sv)
        if not ref1_val and len(ref_parts) >= 1:
            ref1_val = ref_parts[0]
        if not ref2_val and len(ref_parts) >= 2:
            ref2_val = ref_parts[1]

        # Si quedaron columnas de texto adicionales útiles (ej. Tercero/Nombre no capturado), incluir en texto_completo
        usados = set([col_fecha, col_credito, col_debito, col_valor, col_naturaleza] + col_desc_list + col_ref_list)
        extra_parts = []
        for ci, cell in enumerate(row):
            if ci in usados or cell is None:
                continue
            s = str(cell).strip()
            if s and len(s) <= 80 and not re.match(r"^[\d.,$\-\s]+$", s):
                extra_parts.append(s)

        raw_desc = " - ".join(desc_parts).strip()
        raw_ref = " | ".join(ref_parts).strip()
        desc_completa = " ".join(p for p in [raw_desc, raw_ref, " ".join(extra_parts)] if p).strip()

        if es_fila_ruido_o_resumen(desc_completa):
            descartados += 1
            continue
        # En archivos de columna única (sin columna Crédito explícita), filtrar también débitos obvios sin signo
        if col_credito == -1 and col_naturaleza == -1 and es_descripcion_debito(raw_desc):
            descartados += 1
            continue

        transacciones.append({
            "fecha": fecha_str,
            "aa": aa,
            "mes": mes,
            "dia": dia,
            "descripcion": raw_desc or raw_ref or desc_completa or "ABONO BANCARIO",
            "referencia": raw_ref,
            "referencia1": ref1_val,
            "referencia2": ref2_val,
            "texto_completo": quitar_tildes(desc_completa),
            "valor": round(float(valor), 2),
            "valorFmt": f"${valor:,.0f}".replace(",", ".")
        })

    return transacciones, descartados


def _leer_xls_binario(archivo_bytes: bytes) -> List[List[Any]]:
    """Lee un archivo Excel antiguo .xls usando xlrd (convirtiendo fechas Excel a datetime)."""
    import xlrd  # type: ignore
    wb = xlrd.open_workbook(file_contents=archivo_bytes)
    mejor_filas: List[List[Any]] = []
    for sheet in wb.sheets():
        filas_hoja: List[List[Any]] = []
        for rx in range(sheet.nrows):
            row_vals = []
            for cx in range(sheet.ncols):
                cell = sheet.cell(rx, cx)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        tup = xlrd.xldate_as_tuple(cell.value, wb.datemode)
                        row_vals.append(datetime.datetime(*tup[:3]))
                    except Exception:
                        row_vals.append(cell.value)
                elif cell.ctype == xlrd.XL_CELL_NUMBER and float(cell.value).is_integer():
                    row_vals.append(int(cell.value))
                else:
                    row_vals.append(cell.value)
            if any(v is not None and str(v).strip() != "" for v in row_vals):
                filas_hoja.append(row_vals)
        if len(filas_hoja) > len(mejor_filas):
            mejor_filas = filas_hoja
    return mejor_filas


def _decodificar_texto_seguro(archivo_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1", "cp850"):
        try:
            return archivo_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return archivo_bytes.decode("latin1", errors="replace")


def _leer_csv_o_html(archivo_bytes: bytes) -> Tuple[List[List[Any]], str]:
    texto = _decodificar_texto_seguro(archivo_bytes)
    muestra_low = texto[:4096].lower()

    # Muchos bancos colombianos exportan reportes .xls que en realidad son HTML <table>
    if "<table" in muestra_low or "<tr" in muestra_low:
        parser = _HTMLTableParser()
        parser.feed(texto)
        if parser.rows:
            return parser.rows, "HTML/Excel Bancario"

    # Detectar delimitador real en líneas con más columnas
    lineas_muestra = [ln for ln in texto.splitlines()[:40] if ln.strip()]
    sample = "\n".join(lineas_muestra)
    counts = {
        ";": sample.count(";"),
        ",": sample.count(","),
        "\t": sample.count("\t"),
        "|": sample.count("|"),
    }
    delim = max(counts, key=counts.get)
    if counts[delim] == 0:
        delim = ";"

    filas: List[List[Any]] = []
    reader = csv.reader(io.StringIO(texto), delimiter=delim)
    for r in reader:
        if any(cell.strip() for cell in r):
            filas.append(r)
    return filas, f"CSV/TXT ({repr(delim)})"


def parsear_archivo_extracto_detallado(
    archivo_bytes: bytes,
    nombre_archivo: str,
    pdf_password: str = ""
) -> Dict[str, Any]:
    """
    Parsea un archivo de movimientos o extracto bancario de cualquier banco colombiano
    (.xlsx, .xlsm, .xls, .csv, .txt, .pdf) y retorna metadata + lista de transacciones.
    """
    fn_lower = (nombre_archivo or "").lower().strip()

    # 1. PDF
    if fn_lower.endswith(".pdf") or archivo_bytes[:4] == b"%PDF":
        txs, banco, descartados = _extraer_transacciones_pdf(archivo_bytes, nombre_archivo, pdf_password=pdf_password)
        return {
            "transacciones": txs,
            "banco_detectado": banco,
            "formato_detectado": "Extracto PDF",
            "descartados_banco": descartados,
            "total_filas_leidas": len(txs) + descartados
        }

    filas_raw: List[List[Any]] = []
    formato_det = "Excel"

    # 2. Excel moderno (.xlsx, .xlsm, .xltx)
    if fn_lower.endswith((".xlsx", ".xlsm", ".xltx")) or archivo_bytes[:2] == b"PK":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(archivo_bytes), data_only=True, read_only=True)
            mejor_txs: List[Dict[str, Any]] = []
            mejor_desc = 0
            mejor_filas: List[List[Any]] = []
            muestra_texto_parts: List[str] = []

            for sname in wb.sheetnames:
                ws = wb[sname]
                f_hoja = []
                for row in ws.iter_rows(values_only=True):
                    if any(cell is not None and str(cell).strip() != "" for cell in row):
                        f_hoja.append([c for c in row])
                if not f_hoja:
                    continue
                for fr in f_hoja[:10]:
                    muestra_texto_parts.append(" ".join(str(x or "") for x in fr))
                txs_h, desc_h = _procesar_filas_tabulares(f_hoja)
                if len(txs_h) > len(mejor_txs):
                    mejor_txs = txs_h
                    mejor_desc = desc_h
                    mejor_filas = f_hoja
            wb.close()

            banco = detectar_banco_en_texto(" ".join(muestra_texto_parts), nombre_archivo)
            return {
                "transacciones": mejor_txs,
                "banco_detectado": banco,
                "formato_detectado": "Movimientos Excel (.xlsx)",
                "descartados_banco": mejor_desc,
                "total_filas_leidas": len(mejor_filas)
            }
        except Exception as ex_xlsx:
            # Si venía con extensión .xlsx pero es texto/HTML/xls, intentar fallbacks
            if not fn_lower.endswith(".xls"):
                try:
                    filas_raw, formato_det = _leer_csv_o_html(archivo_bytes)
                except Exception:
                    raise ValueError(f"Error leyendo archivo Excel: {ex_xlsx}")

    # 3. Excel clásico (.xls) — binario OLE2 o HTML/TSV disfrazado
    if not filas_raw and fn_lower.endswith(".xls"):
        try:
            filas_raw = _leer_xls_binario(archivo_bytes)
            formato_det = "Movimientos Excel (.xls)"
        except Exception:
            # Fallback automático a HTML table o CSV/TSV
            filas_raw, formato_det = _leer_csv_o_html(archivo_bytes)

    # 4. CSV / TXT u otros
    if not filas_raw:
        filas_raw, formato_det = _leer_csv_o_html(archivo_bytes)

    if not filas_raw:
        return {
            "transacciones": [],
            "banco_detectado": detectar_banco_en_texto("", nombre_archivo),
            "formato_detectado": formato_det,
            "descartados_banco": 0,
            "total_filas_leidas": 0
        }

    muestra_cab = " ".join(" ".join(str(c or "") for c in r) for r in filas_raw[:15])
    banco = detectar_banco_en_texto(muestra_cab, nombre_archivo)
    default_year = datetime.datetime.now().year
    m_yr = re.search(r"\b(202[0-9])\b", muestra_cab)
    if m_yr:
        default_year = int(m_yr.group(1))

    txs, descartados = _procesar_filas_tabulares(filas_raw, default_year=default_year)
    return {
        "transacciones": txs,
        "banco_detectado": banco,
        "formato_detectado": formato_det,
        "descartados_banco": descartados,
        "total_filas_leidas": len(filas_raw)
    }


def parsear_archivo_extracto(
    archivo_bytes: bytes,
    nombre_archivo: str,
    pdf_password: str = ""
) -> List[Dict[str, Any]]:
    """Interfaz compatible que retorna únicamente la lista de transacciones de abono."""
    return parsear_archivo_extracto_detallado(
        archivo_bytes, nombre_archivo, pdf_password=pdf_password
    )["transacciones"]


# ==============================================================================
# LECTOR DE PLANILLA VACÍA EXISTENTE (OPCIONAL, PARA ENRIQUECER UNIDADES/FACTURAS)
# ==============================================================================
def es_archivo_planilla_pagos(contenido: bytes, nombre_archivo: str) -> bool:
    """
    Detecta si un archivo Excel subido es una Planilla de Pagos de Lefacturamos
    (PLANILLA PARA ENTRADA DE PAGOS / PLANILLA.xlsm) para impedir que se lea por error
    como un extracto bancario (lo que convertiría 'Valor Facturado' en abonos falsos).
    """
    fname_up = quitar_tildes(nombre_archivo or "")
    if not (fname_up.endswith(".XLSX") or fname_up.endswith(".XLSM") or fname_up.endswith(".XLS")):
        return False
    if "PLANILLA PARA ENTRADA DE PAGOS" in fname_up or fname_up.startswith("PLANILLA_") or fname_up == "PLANILLA.XLSM":
        return True
    if fname_up.endswith(".XLS"):
        return False
    try:
        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        ws = wb["Resultado"] if "Resultado" in wb.sheetnames else wb.active
        texto_cab = []
        for idx, row in enumerate(ws.iter_rows(min_row=1, max_row=10, values_only=True)):
            if idx >= 10:
                break
            texto_cab.append(quitar_tildes(" ".join(str(c or "") for c in row)))
        wb.close()
        joined = " | ".join(texto_cab)
        if "PLANILLA PAGOS Y NOVEDADES" in joined:
            return True
        if "VALOR FACTURADO" in joined and ("VALOR PAGOS 1" in joined or "SALDOS PENDIENTES" in joined):
            return True
    except Exception:
        pass
    return False


def leer_unidades_desde_planilla_base(planilla_bytes: bytes) -> List[Dict[str, Any]]:
    """
    Lee las filas de unidades (Bloque, Apto, Nº Fac, Coeficiente, Valor Facturado)
    desde la hoja 'Resultado' de una PLANILLA.xlsm / PLANILLA PARA ENTRADA DE PAGOS.xlsx.
    """
    wb = openpyxl.load_workbook(io.BytesIO(planilla_bytes), data_only=True, read_only=True)
    ws = wb["Resultado"] if "Resultado" in wb.sheetnames else wb.active
    unidades = []
    en_tabla = False
    for row in ws.iter_rows(values_only=True):
        c0 = quitar_tildes(str(row[0] or "")) if len(row) > 0 else ""
        c1 = quitar_tildes(str(row[1] or "")) if len(row) > 1 else ""
        if not en_tabla:
            if "BLOQUE" in c0 and "APTO" in c1:
                en_tabla = True
            continue
        if "ANOTACIONES" in c0:
            break
        bloq = str(row[0] if len(row) > 0 and row[0] is not None else "").strip()
        apto = str(row[1] if len(row) > 1 and row[1] is not None else "").strip()
        if not apto:
            continue
        fac = row[2] if len(row) > 2 else ""
        coef = normalizar_coeficiente(row[3] if len(row) > 3 else 0)
        val_fac = limpiar_valor_moneda(row[4] if len(row) > 4 else 0)
        unidades.append({
            "bloq": bloq or "00",
            "bloque": bloq or "00",
            "apto": apto,
            "unidad": apto,
            "fac": fac or "",
            "coefNum": coef,
            "totalFinal": val_fac,
            "admon": val_fac,
            "propietario": ""
        })
    wb.close()
    return unidades


# ==============================================================================
# MOTOR INTELIGENTE DE MATCHING (CRUCE EXTRACTO VS EDIFICIO DBPLUS)
# ==============================================================================
def extraer_posibles_aptos(texto: str, cod_edificio: str = "") -> Tuple[List[str], List[str]]:
    """
    Extrae posibles identificadores de inmueble de una descripción o referencia bancaria.
    Retorna (explicitos_alta_confianza, sueltos_contexto), filtrando falsos positivos
    como años (2018-2035), códigos de sucursal/oficina/cajero/convenio/cuenta o código del edificio.
    """
    t = quitar_tildes(texto)
    explicitos: List[str] = []
    sueltos: List[str] = []

    # 1. Prefijos explícitos (APTO 302, APT-0302, LOCAL 01, LC01, CASA 12, OFI 405, T1 302)
    pats_exp = [
        r"(?:APTO|APT|APARTAMENTO|APART|OFICINA|OFI|OF|LOCAL|LOC|CASA|CS|PENTHOUSE|PH|PARQ|GAR|BODEGA|CONSULTORIO|CONS)[\s\-_.:#]*([A-Z]{0,2}\d{1,5}[A-Z]?)",
        r"\b(LC\d{1,3}|LO\d{1,3}|OF\d{2,4}|CS\d{1,3}|PH\d{1,3})\b",
        r"#\s*([A-Z]{0,2}\d{2,5})\b",
    ]
    for p in pats_exp:
        for e in re.findall(p, t, flags=re.IGNORECASE):
            e_str = str(e).strip().upper()
            if e_str and e_str not in explicitos:
                explicitos.append(e_str)

    # 1b. Código de edificio + apto concatenado (ej. 49010103 o 4901-0103)
    cod_clean = re.sub(r"[^0-9]", "", str(cod_edificio or ""))
    if len(cod_clean) == 4:
        for m_cod in re.findall(rf"\b{cod_clean}[\s\-_]?(\d{{3,4}})\b", t):
            if m_cod not in explicitos:
                explicitos.append(m_cod)

    # 2. Enmascarar números ligados a sucursales/oficinas/cajeros/cuentas/teléfonos/convenios
    # para que NO se confundan con un apartamento al buscar números sueltos
    t_limpio = re.sub(
        r"\b(?:SUC(?:URSAL)?|OFIC(?:INA)?|CAJ(?:ERO)?|CTA|CUENTA|CONV(?:ENIO)?|AUT(?:ORIZACION)?|EXITO|CARULLA|BANCOLOMBIA|DAVIVIENDA|NIT|TEL|CEL|PISO|CRA|CLL|CALLE|CARRERA|AV)\s*[:#\-]?\s*\d{2,10}\b",
        " ",
        t,
        flags=re.IGNORECASE,
    )

    # Números sueltos de 2 a 4 dígitos (descartando años 2018..2035 y código del edificio)
    for e in re.findall(r"\b(\d{2,4})\b", t_limpio):
        e_str = str(e).strip()
        if len(e_str) == 4 and 2018 <= int(e_str) <= 2035:
            continue
        if cod_clean and e_str == cod_clean:
            continue
        if e_str not in explicitos and e_str not in sueltos:
            sueltos.append(e_str)

    return explicitos, sueltos


def _valor_coincide_unidad(valor: float, u: Dict[str, Any]) -> bool:
    tot_f = float(u.get("totalFinal", 0.0) or 0.0)
    adm_f = float(u.get("admon", 0.0) or 0.0)
    desc_f = float(u.get("valdesc", 0.0) or 0.0)
    return (
        (tot_f > 0 and abs(tot_f - valor) < 1.5)
        or (adm_f > 0 and abs(adm_f - valor) < 1.5)
        or (tot_f > 0 and desc_f > 0 and abs((tot_f - desc_f) - valor) < 1.5)
    )


def conciliar_extracto_con_edificio(
    transacciones: List[Dict[str, Any]],
    datos_edificio: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Motor de conciliación multi-pasada con doble verificación cruzada.
    Cruza cada abono bancario (descripcion, referencia1, referencia2) contra el maestro
    MMxxxx.DBF del edificio (NOM propietario, CC_NIT, NOMINQ inquilino, CLAVE y REFER):
    - Evalúa 4 canales independientes (CLAVE, CC_NIT, Ref1/Ref2/Apto, NOM/NOMINQ)
    - Si 2+ canales coinciden en el mismo apto -> Doble verificación (99-100%, verde)
    - Si 2 canales fuertes se contradicen -> Alerta de conflicto (amarillo, revisión manual)
    - Si un CC_NIT o nombre posee varios aptos -> desempata por apto explícito o valor exacto;
      si sigue empatado, jamás adivina al azar.
    - Nunca asigna automáticamente pagos ambiguos por solo valor repetido.
    """
    unidades_raw = datos_edificio.get("unidades", [])
    unidades = [normalizar_unidad_dbplus(u) for u in unidades_raw if (u.get("apto") or u.get("unidad"))]
    info_ed = datos_edificio.get("edificio", {})
    cod_edificio = str(datos_edificio.get("codigo", "")).replace("cj_", "").strip()

    # Índices multi-campo desde el maestro MMxxxx.DBF
    map_apto_directo: Dict[str, Dict[str, Any]] = {}
    map_clave: Dict[str, Dict[str, Any]] = {}
    map_refer: Dict[str, List[Dict[str, Any]]] = {}
    map_cc: Dict[str, List[Dict[str, Any]]] = {}
    map_nombres: List[Dict[str, Any]] = []

    stopwords_nom = {
        "EDIFICIO", "CONJUNTO", "APTO", "APARTAMENTO", "SENOR", "SENORA",
        "PROPIETARIO", "PROPIETARIOS", "INQUILINO", "INQ", "DEL", "LAS", "LOS",
        "PARA", "CON", "INMOBILIARIA", "ARRENDAMIENTOS", "HOLDINGS", "SAS",
        "LTDA", "BANCO", "LOCAL", "CASA", "PAGO", "PROV", "CONSIG", "EFECTIVO",
        "TRANSFERENCIA", "PSE", "COLOMBIA", "MEDELLIN", "BOGOTA", "SUCURSAL"
    }

    for u in unidades:
        apto_raw = u["apto"].upper()
        apto_norm = apto_raw.zfill(4) if apto_raw.isdigit() else apto_raw
        apto_sin_ceros = str(int(apto_raw)) if apto_raw.isdigit() else apto_raw
        bloq = u["bloq"].upper()
        bloq_2 = bloq.zfill(2) if bloq.isdigit() else bloq[:2].ljust(2, "0")
        clave_sint = f"{cod_edificio[-2:].zfill(2)}{bloq_2}{apto_norm}"

        map_apto_directo[apto_norm] = u
        map_apto_directo[apto_raw] = u
        if len(apto_sin_ceros) >= 2:
            map_apto_directo.setdefault(apto_sin_ceros, u)
        if bloq not in ("00", "0", "AP", ""):
            map_apto_directo[f"{bloq}{apto_raw}"] = u
            map_apto_directo[f"{bloq}-{apto_sin_ceros}"] = u
        if cod_edificio.isdigit() and len(cod_edificio) == 4:
            map_apto_directo[f"{cod_edificio}{apto_norm}"] = u

        map_clave[clave_sint] = u
        clave_mm = quitar_tildes(u.get("clave", "")).strip()
        if len(clave_mm) >= 5:
            map_clave[clave_mm] = u

        refer_mm = quitar_tildes(u.get("refer", "")).strip()
        if refer_mm:
            map_refer.setdefault(refer_mm, []).append(u)
            if refer_mm.isdigit():
                r_norm = refer_mm.zfill(4)
                if u not in map_refer.setdefault(r_norm, []):
                    map_refer[r_norm].append(u)

        # Indexar CC_NIT como LISTA (un propietario/empresa puede tener varios aptos!)
        cc_clean = re.sub(r"[^0-9]", "", u.get("cc_nit") or u.get("cc") or "")
        if len(cc_clean) >= 6:
            if u not in map_cc.setdefault(cc_clean, []):
                map_cc[cc_clean].append(u)
            if len(cc_clean) >= 10:
                # NIT con dígito de verificación (10 dígitos) -> indexar también base de 9 dígitos
                base9 = cc_clean[:9]
                if u not in map_cc.setdefault(base9, []):
                    map_cc[base9].append(u)

        # Indexar NOM (propietario) Y NOMINQ (inquilino/arrendatario) desde MMxxxx.DBF
        for campo_nom, etiqueta_persona in (
            (u.get("nom") or u.get("propietario") or "", "Propietario NOM"),
            (u.get("nominq") or u.get("inquilino") or "", "Inquilino NOMINQ"),
        ):
            nombre_up = quitar_tildes(campo_nom)
            if not nombre_up:
                continue
            palabras = [w for w in re.split(r"[^A-Z0-9]", nombre_up) if len(w) >= 3 and w not in stopwords_nom]
            if palabras:
                map_nombres.append({
                    "unidad": u,
                    "nombre_completo": nombre_up,
                    "palabras": palabras,
                    "origen": etiqueta_persona,
                })

    # Frecuencia de cada palabra/apellido por unidad distinta (para distinguir apellidos únicos)
    unidades_por_palabra: Dict[str, set] = {}
    for item in map_nombres:
        ap_id = item["unidad"]["apto"]
        for w in set(item["palabras"]):
            unidades_por_palabra.setdefault(w, set()).add(ap_id)
    freq_palabras = {w: len(s) for w, s in unidades_por_palabra.items()}

    def _desempatar_unidades(cands: List[Dict[str, Any]], valor_tx: float, ref_tokens: List[str], explicitos_tx: List[str]) -> Tuple[Optional[Dict[str, Any]], str]:
        """Si una cédula/NIT o nombre pertenece a varios aptos, desempata con apto explícito o valor exacto."""
        if len(cands) == 1:
            return cands[0], ""
        # 1. ¿Alguno de los aptos del propietario aparece en ref1/ref2 o texto explícito?
        cands_set = {c["apto"].upper().zfill(4) if c["apto"].isdigit() else c["apto"].upper(): c for c in cands}
        for tok in list(ref_tokens) + list(explicitos_tx):
            tn = tok.zfill(4) if tok.isdigit() else tok
            if tn in cands_set:
                return cands_set[tn], f"desempatado por Apto {cands_set[tn]['apto']}"
        # 2. ¿El valor del pago coincide exactamente con SOLO UNO de los aptos de ese propietario?
        con_val = [c for c in cands if _valor_coincide_unidad(valor_tx, c)]
        if len(con_val) == 1:
            return con_val[0], f"desempatado por valor exacto de Apto {con_val[0]['apto']}"
        return None, ""

    pagos_clasificados = []
    total_recaudado = 0.0
    count_verde = 0
    count_amarillo = 0
    count_rojo = 0
    aptos_sugeridos_por_valor: set = set()

    for idx, tx in enumerate(transacciones):
        desc_up = quitar_tildes(str(tx.get("descripcion") or ""))
        ref1_up = quitar_tildes(str(tx.get("referencia1") or ""))
        ref2_up = quitar_tildes(str(tx.get("referencia2") or ""))
        ref_all_up = quitar_tildes(str(tx.get("referencia") or f"{ref1_up} {ref2_up}")).strip()
        texto = quitar_tildes(tx.get("texto_completo") or f"{desc_up} {ref1_up} {ref2_up} {ref_all_up}")
        valor = float(tx["valor"])
        total_recaudado += valor

        # Tokens limpios de referencia1 y referencia2 por separado
        def _tokens_ref(r_txt: str) -> List[str]:
            return [t for t in re.split(r"[\s|,\-/;:]+", r_txt) if t]

        toks_ref1 = _tokens_ref(ref1_up)
        toks_ref2 = _tokens_ref(ref2_up)
        toks_ref_all = toks_ref1 + [t for t in toks_ref2 if t not in toks_ref1]
        for t_extra in _tokens_ref(ref_all_up):
            if t_extra not in toks_ref_all:
                toks_ref_all.append(t_extra)

        explicitos_txt, sueltos_txt = extraer_posibles_aptos(f"{desc_up} {ref1_up} {ref2_up}", cod_edificio=cod_edificio)

        # ----------------------------------------------------------------------
        # EVALUACIÓN INDEPENDIENTE DE 4 CANALES (PARA DOBLE CHEQUEO CRUZADO)
        # ----------------------------------------------------------------------
        senales: List[Dict[str, Any]] = []
        nota_ambigua_dueno = ""

        # CANAL 1: CLAVE DBPlus en Ref1, Ref2 o Descripción
        for clave, u in map_clave.items():
            donde = (
                "Ref1" if clave in ref1_up else
                ("Ref2" if clave in ref2_up else ("Descripción" if clave in texto else ""))
            )
            if donde:
                senales.append({
                    "canal": "clave",
                    "unidad": u,
                    "confianza": 100,
                    "detalle": f"CLAVE {clave} en {donde}",
                })
                break

        # CANAL 2: CC_NIT (Cédula / NIT del maestro MMxxxx) en Ref1, Ref2 o Descripción
        # Buscar coincidencia exacta de secuencia de dígitos (evitar subcadenas accidentales)
        digs_ref1 = re.findall(r"\d{6,14}", ref1_up)
        digs_ref2 = re.findall(r"\d{6,14}", ref2_up)
        digs_desc = re.findall(r"\d{6,14}", texto)
        cc_encontrada = None
        cc_donde = ""
        for fuente_digs, etiqueta_f in ((digs_ref1, "Ref1"), (digs_ref2, "Ref2"), (digs_desc, "Descripción")):
            for d_tok in fuente_digs:
                d_sin_ceros = d_tok.lstrip("0") or d_tok
                for cand_d in (d_tok, d_sin_ceros, d_sin_ceros[:9] if len(d_sin_ceros) >= 10 else ""):
                    if cand_d and cand_d in map_cc:
                        cc_encontrada = (cand_d, map_cc[cand_d])
                        cc_donde = etiqueta_f
                        break
                if cc_encontrada:
                    break
            if cc_encontrada:
                break

        if cc_encontrada:
            cc_val, cc_cands = cc_encontrada
            u_cc, nota_des = _desempatar_unidades(cc_cands, valor, toks_ref_all, explicitos_txt)
            if u_cc:
                det_cc = f"CC_NIT {cc_val} en {cc_donde}" + (f" ({nota_des})" if nota_des else "")
                senales.append({
                    "canal": "cc_nit",
                    "unidad": u_cc,
                    "confianza": 98 if not nota_des else 94,
                    "detalle": det_cc,
                })
            else:
                aptos_cc = ", ".join(c["apto"] for c in cc_cands[:5])
                nota_ambigua_dueno = f"CC_NIT {cc_val} ({cc_donde}) tiene varios aptos ({aptos_cc}) — elegir apto"

        # CANAL 3: Referencia 1 / Referencia 2 / REFER / APTO explícito
        u_ref_hit = None
        conf_ref_hit = 0
        det_ref_hit = ""

        # 3a. Ref1 y Ref2 directas contra REFER / APTO / cod_edificio+APTO
        for toks_src, etiq_src in ((toks_ref1, "Ref1"), (toks_ref2, "Ref2"), (toks_ref_all, "Referencia")):
            for rt in toks_src:
                rt_up = rt.upper()
                rt_norm = rt_up.zfill(4) if rt_up.isdigit() else rt_up
                # Evitar confundir el código del edificio o un año con un apartamento
                if rt_up.isdigit() and (rt_up == cod_edificio or (len(rt_up) == 4 and 2018 <= int(rt_up) <= 2035)):
                    continue
                if rt_norm in map_refer and len(map_refer[rt_norm]) == 1:
                    u_ref_hit = map_refer[rt_norm][0]
                    conf_ref_hit = 96
                    det_ref_hit = f"{etiq_src} directa ({u_ref_hit['apto']})"
                    break
                if rt_norm in map_apto_directo:
                    u_ref_hit = map_apto_directo[rt_norm]
                    conf_ref_hit = 96
                    det_ref_hit = f"{etiq_src} directa ({u_ref_hit['apto']})"
                    break
                if rt_up in map_apto_directo:
                    u_ref_hit = map_apto_directo[rt_up]
                    conf_ref_hit = 96
                    det_ref_hit = f"{etiq_src} directa ({u_ref_hit['apto']})"
                    break
            if u_ref_hit:
                break

        # 3b. Apto explícito en texto (APTO 0307, AP0307, 49010307, #307)
        if not u_ref_hit:
            for p in explicitos_txt:
                p_norm = p.zfill(4) if p.isdigit() else p
                if p_norm in map_apto_directo:
                    u_ref_hit = map_apto_directo[p_norm]
                    conf_ref_hit = 95
                    det_ref_hit = f"Inmueble explícito ({u_ref_hit['apto']})"
                    break
                if p in map_apto_directo:
                    u_ref_hit = map_apto_directo[p]
                    conf_ref_hit = 95
                    det_ref_hit = f"Inmueble explícito ({u_ref_hit['apto']})"
                    break

        # 3c. Número suelto limpio en texto (solo si no hubo explícito ni ref directa)
        if not u_ref_hit:
            for p in sueltos_txt:
                p_norm = p.zfill(4) if p.isdigit() else p
                if p_norm in map_apto_directo:
                    u_ref_hit = map_apto_directo[p_norm]
                    # Si el valor además coincide con el apto, confianza alta (90); si no, 82 para verificación
                    conf_ref_hit = 90 if _valor_coincide_unidad(valor, u_ref_hit) else 82
                    det_ref_hit = f"Número detectado en descripción ({u_ref_hit['apto']})"
                    break

        if u_ref_hit:
            senales.append({
                "canal": "ref_apto",
                "unidad": u_ref_hit,
                "confianza": conf_ref_hit,
                "detalle": det_ref_hit,
            })

        # CANAL 4: Nombre del Propietario (NOM) o Inquilino (NOMINQ) en Desc + Ref1 + Ref2
        tokens_tx = set(re.findall(r"[A-Z0-9]{3,}", texto))
        mejores_nom: List[Tuple[int, int, Dict[str, Any], str, str]] = []
        for item in map_nombres:
            matches_w = [w for w in item["palabras"] if w in tokens_tx]
            coinc = len(matches_w)
            if coinc >= 2:
                # Ponderar palabras más largas/raras
                peso = sum(2 if freq_palabras.get(w, 99) == 1 else 1 for w in matches_w)
                mejores_nom.append((coinc, peso, item["unidad"], item["nombre_completo"], item["origen"]))
            elif coinc == 1 and len(matches_w[0]) >= 5 and freq_palabras.get(matches_w[0], 99) == 1:
                mejores_nom.append((1, 2, item["unidad"], item["nombre_completo"], item["origen"]))

        if mejores_nom:
            mejores_nom.sort(key=lambda x: (x[0], x[1]), reverse=True)
            top_coinc, top_peso = mejores_nom[0][0], mejores_nom[0][1]
            # Agrupar todos los empates con el mejor puntaje (por si el mismo propietario tiene 2+ aptos)
            empatados = []
            vistos_ap = set()
            for c_n, p_n, u_n, nom_n, orig_n in mejores_nom:
                if c_n == top_coinc and p_n == top_peso and u_n["apto"] not in vistos_ap:
                    vistos_ap.add(u_n["apto"])
                    empatados.append((u_n, nom_n, orig_n))

            if len(empatados) == 1:
                u_n, nom_n, orig_n = empatados[0]
                conf_n = 92 if top_coinc >= 2 else 74
                senales.append({
                    "canal": "nombre",
                    "unidad": u_n,
                    "confianza": conf_n,
                    "detalle": f"{orig_n} ({nom_n[:28]})",
                })
            else:
                u_des, nota_des = _desempatar_unidades([e[0] for e in empatados], valor, toks_ref_all, explicitos_txt)
                if u_des:
                    orig_n = next((e[2] for e in empatados if e[0]["apto"] == u_des["apto"]), "NOM")
                    nom_n = next((e[1] for e in empatados if e[0]["apto"] == u_des["apto"]), "")
                    senales.append({
                        "canal": "nombre",
                        "unidad": u_des,
                        "confianza": 91 if top_coinc >= 2 else 78,
                        "detalle": f"{orig_n} ({nom_n[:24]}, {nota_des})",
                    })
                elif not nota_ambigua_dueno:
                    aptos_n = ", ".join(e[0]["apto"] for e in empatados[:5])
                    nota_ambigua_dueno = f"{empatados[0][2]} '{empatados[0][1][:22]}' tiene varios aptos ({aptos_n}) — elegir apto"

        # ----------------------------------------------------------------------
        # DOBLE CHEQUEO CRUZADO (CONSENSOS vs CONFLICTOS)
        # ----------------------------------------------------------------------
        unidad_match = None
        confianza = 0
        criterio = nota_ambigua_dueno or "No Identificado"
        sugerencias: List[str] = []

        if senales:
            # Agrupar señales por apartamento propuesto
            por_apto: Dict[str, List[Dict[str, Any]]] = {}
            for s in senales:
                ap_k = s["unidad"]["apto"]
                por_apto.setdefault(ap_k, []).append(s)

            # Ordenar apartamentos candidatos por: (mejor confianza, cantidad de señales que coinciden, valor coincide)
            ranking = sorted(
                por_apto.items(),
                key=lambda kv: (
                    len(kv[1]) >= 2,
                    max(x["confianza"] for x in kv[1]),
                    _valor_coincide_unidad(valor, kv[1][0]["unidad"]),
                    len(kv[1]),
                ),
                reverse=True,
            )

            top_apto, top_senales = ranking[0]
            top_conf = max(x["confianza"] for x in top_senales)
            u_top = top_senales[0]["unidad"]

            # ¿Existe contradicción fuerte con otro apartamento? (ej: Ref1 dice Apto A, CC_NIT/NOM dice Apto B)
            hay_conflicto = False
            conflicto_txt = ""
            if len(ranking) >= 2:
                seg_apto, seg_senales = ranking[1]
                seg_conf = max(x["confianza"] for x in seg_senales)
                if top_conf >= 85 and seg_conf >= 85:
                    hay_conflicto = True
                    conflicto_txt = (
                        f"Conflicto: {top_senales[0]['detalle']} vs {seg_senales[0]['detalle']} — verificar apto"
                    )

            if hay_conflicto:
                # Ante contradicción entre 2 señales fuertes, NUNCA asumir a ciegas -> bajar a amarillo para revisión
                unidad_match = u_top
                confianza = 58
                criterio = conflicto_txt
                sugerencias = [top_apto, ranking[1][0]]
            else:
                unidad_match = u_top
                val_ok = _valor_coincide_unidad(valor, u_top)
                detalles_unidos = " + ".join(x["detalle"] for x in top_senales)
                if len(top_senales) >= 2:
                    confianza = min(100, max(top_conf, 97) + (2 if val_ok else 1))
                    criterio = f"Verificación múltiple: {detalles_unidos}" + (" + Valor exacto" if val_ok else "")
                else:
                    confianza = min(99, top_conf + (4 if val_ok and top_conf < 95 else 0))
                    criterio = detalles_unidos + (" + Valor exacto" if val_ok else "")

        # ----------------------------------------------------------------------
        # ÚLTIMO RECURSO: COINCIDENCIA POR VALOR ÚNICO (solo si 0 señales arriba)
        # ----------------------------------------------------------------------
        if not unidad_match and not nota_ambigua_dueno:
            unidades_con_valor = [u for u in unidades if _valor_coincide_unidad(valor, u)]
            if len(unidades_con_valor) == 1:
                cand_apto = unidades_con_valor[0]["apto"]
                if cand_apto not in aptos_sugeridos_por_valor:
                    confianza = 68
                    criterio = f"Valor único coincide con Apto {cand_apto} (verificar)"
                    sugerencias = [cand_apto]
                    aptos_sugeridos_por_valor.add(cand_apto)
                else:
                    confianza = 35
                    criterio = f"Otro pago con valor de Apto {cand_apto} sin referencia — asignar manualmente"
                    sugerencias = []
            elif len(unidades_con_valor) > 1:
                muestra = ", ".join(u["apto"] for u in unidades_con_valor[:5])
                extra_txt = "..." if len(unidades_con_valor) > 5 else ""
                confianza = 35
                criterio = f"Ambiguo: valor coincide con {len(unidades_con_valor)} aptos ({muestra}{extra_txt}) — asignar manualmente"
                sugerencias = []

        # Semáforo final
        if confianza >= 85 and unidad_match:
            color = "verde"
            count_verde += 1
            ident_flag = "1"
            destino = "planilla"
        elif confianza >= 65 and (unidad_match or len(sugerencias) == 1):
            color = "amarillo"
            count_amarillo += 1
            ident_flag = "1" if unidad_match else "N"
            destino = "planilla" if (unidad_match or len(sugerencias) == 1) else "novedad"
        elif confianza >= 55 and unidad_match:
            # Conflicto entre 2 señales: mostrar en amarillo pero mandar a novedad hasta confirmar
            color = "amarillo"
            count_amarillo += 1
            ident_flag = "N"
            destino = "novedad"
        else:
            color = "rojo"
            count_rojo += 1
            ident_flag = "N"
            destino = "novedad"

        apto_asignado = unidad_match["apto"] if (unidad_match and confianza >= 55) else (sugerencias[0] if len(sugerencias) == 1 and confianza >= 65 else "")
        u_para_mostrar = unidad_match
        if not u_para_mostrar and apto_asignado:
            u_para_mostrar = map_apto_directo.get(apto_asignado) or map_apto_directo.get(apto_asignado.zfill(4))

        propietario_asignado = u_para_mostrar.get("propietario", "") if u_para_mostrar else ""
        bloq_asignado = u_para_mostrar.get("bloq", "00") if u_para_mostrar else "00"

        imputacion = imputar_pago_ley675(valor, u_para_mostrar) if u_para_mostrar else {
            "admon": valor, "interes": 0, "otros": 0, "extra": 0, "multa": 0, "ser_pub": 0, "ser_serv": 0, "notas_dc": 0
        }

        pagos_clasificados.append({
            "id": f"pago_{idx+1}",
            "indice": idx + 1,
            "incluir": True,
            "destino": destino,  # "planilla" (Resultado) | "novedad" (NOV_PLAN Recibos Adicionales)
            "fecha": tx["fecha"],
            "aa": tx["aa"],
            "mes": tx["mes"],
            "dia": tx["dia"],
            "descripcion": tx["descripcion"],
            "referencia": tx.get("referencia", ""),
            "referencia1": tx.get("referencia1", ""),
            "referencia2": tx.get("referencia2", ""),
            "valor": valor,
            "valorFmt": tx["valorFmt"],
            "apto": apto_asignado,
            "bloq": bloq_asignado,
            "propietario": propietario_asignado,
            "confianza": confianza,
            "color": color,
            "criterio": criterio,
            "sugerencias": sugerencias,
            "ident": ident_flag,
            "concepto_adicional": tx["descripcion"][:60],
            "imputacion": imputacion
        })

    return {
        "status": "success",
        "codigo_edificio": cod_edificio,
        "edificio": info_ed,
        "unidades": unidades,
        "total_transacciones": len(transacciones),
        "total_recaudado": total_recaudado,
        "total_recaudado_fmt": f"${total_recaudado:,.0f}".replace(",", "."),
        "metricas": {
            "verdes": count_verde,
            "amarillos": count_amarillo,
            "rojos": count_rojo,
            "porcentaje_identificado": round((count_verde / len(transacciones) * 100), 1) if transacciones else 0
        },
        "pagos": pagos_clasificados
    }


# ==============================================================================
# FUSIÓN Y DEDUPLICACIÓN MULTIFUENTE (EXTRACTO + MOVIMIENTOS + CONVENIOS)
# ==============================================================================
def clasificar_tipo_archivo_bancario(nombre_archivo: str, formato_detectado: str = "") -> Tuple[str, int]:
    """
    Identifica si un archivo bancario corresponde a Convenio/Recaudo, Movimientos o Extracto
    y devuelve (etiqueta, prioridad_fusion) donde mayor prioridad = mayor riqueza de referencias.
    """
    nom_up = quitar_tildes(nombre_archivo or "").upper()
    fmt_up = quitar_tildes(formato_detectado or "").upper()
    if any(k in nom_up for k in ("CONVENIO", "RECAUD", "PSE", "CORRESPONSAL", "DETALLE")):
        return ("Convenio", 3)
    if any(k in nom_up for k in ("MOVIMIENTO", "MOV_", "MOV-", "TRANSACC", "HISTORI", "AUXILIAR")):
        return ("Movimientos", 2)
    if any(k in nom_up for k in ("EXTRACTO", "ESTADO_CUENTA", "ESTADODECUENTA")):
        return ("Extracto", 1)
    if "PDF" in fmt_up or nom_up.endswith(".PDF"):
        return ("Extracto PDF", 1)
    return ("Movimientos", 2)


def _parse_fecha_iso_date(fecha_str: Any) -> Optional[datetime.datetime]:
    s = str(fecha_str or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(s[:10], fmt)
        except Exception:
            continue
    return None


def _norm_apto_clave(apto: Any) -> str:
    s = str(apto or "").strip().upper()
    if not s:
        return ""
    return s.zfill(4) if s.isdigit() else s


def fusionar_y_deduplicar_resultados_multifuente(
    archivos_conciliados: List[Dict[str, Any]],
    datos_edificio: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Fusiona los pagos conciliados de 1 o varios archivos bancarios (ej: Extracto + Movimientos + Convenios)
    garantizando que cada pago real de un copropietario quede registrado UNA SOLA VEZ:
    - Nunca fusiona dos transacciones del MISMO archivo (preserva pagos repetidos legítimos).
    - Entre archivos distintos, unifica pagos del mismo día y mismo valor conservando la identificación
      más precisa (ej: Convenio 🟢 Apto 0304 absorbe la línea genérica 🔴 del Extracto PDF).
    - Nunca fusiona dos pagos de archivos distintos si ambos están identificados con alta confianza
      para apartamentos DIFERENTES (dos apartamentos pagando la misma cuota el mismo día).
    - También detecta pagos del mismo apartamento y valor con 1 día de diferencia (desfase de
      compensación entre Convenio/PSE y Extracto bancario), conservando la fecha más temprana.
    """
    if not archivos_conciliados:
        return conciliar_extracto_con_edificio([], datos_edificio)

    # Ordenar archivos por riqueza de información (Convenio > Movimientos > Extracto, luego % identificado)
    ordenados = sorted(
        archivos_conciliados,
        key=lambda a: (
            int(a.get("prioridad", 1)),
            float((a.get("resultado") or {}).get("metricas", {}).get("porcentaje_identificado", 0)),
            len((a.get("resultado") or {}).get("pagos") or []),
        ),
        reverse=True,
    )

    merged: List[Dict[str, Any]] = []
    duplicados_unificados = 0
    total_leidos_brutos = 0
    descartados_total = 0
    bancos_detectados: List[str] = []
    formatos_detectados: List[str] = []
    resumen_archivos: List[Dict[str, Any]] = []

    for f_info in ordenados:
        fid = f_info["file_idx"]
        fname = f_info["nombre"]
        tipo_f = f_info["tipo_fuente"]
        banco_f = f_info.get("banco") or "Extracto Bancario"
        fmt_f = f_info.get("formato") or ""
        desc_f = int(f_info.get("descartados") or 0)
        res_f = f_info.get("resultado") or {}
        pagos_f = list(res_f.get("pagos") or [])

        total_leidos_brutos += len(pagos_f)
        descartados_total += desc_f
        if banco_f and banco_f not in bancos_detectados:
            bancos_detectados.append(banco_f)
        if fmt_f and fmt_f not in formatos_detectados:
            formatos_detectados.append(fmt_f)

        resumen_archivos.append({
            "nombre": fname,
            "tipo_fuente": tipo_f,
            "banco": banco_f,
            "formato": fmt_f,
            "transacciones_leidas": len(pagos_f),
            "descartados": desc_f,
            "verdes": int((res_f.get("metricas") or {}).get("verdes", 0)),
        })

        # Procesar primero los pagos con mayor confianza del archivo actual
        pagos_f_ord = sorted(pagos_f, key=lambda x: int(x.get("confianza") or 0), reverse=True)

        for p in pagos_f_ord:
            val_p = float(p.get("valor") or 0.0)
            dt_p = _parse_fecha_iso_date(p.get("fecha"))
            apto_p = _norm_apto_clave(p.get("apto"))
            conf_p = int(p.get("confianza") or 0)

            best_idx = -1
            best_score = -1
            best_diff_dias = 99

            for m_idx, m in enumerate(merged):
                # Nunca fusionar dos filas del mismo archivo
                if fid in m["_fuentes_ids"]:
                    continue
                if abs(float(m.get("valor") or 0.0) - val_p) >= 1.5:
                    continue

                dt_m = m["_dt"]
                if dt_m is not None and dt_p is not None:
                    diff_dias = abs((dt_m - dt_p).days)
                else:
                    diff_dias = 0 if str(m.get("fecha") or "") == str(p.get("fecha") or "") else 99

                apto_m = _norm_apto_clave(m.get("apto"))
                conf_m = int(m.get("confianza") or 0)

                score = -1
                if diff_dias == 0:
                    # Dos apartamentos distintos con alta confianza NO son duplicados
                    if conf_m >= 85 and conf_p >= 85 and apto_m and apto_p and apto_m != apto_p:
                        continue
                    if apto_m and apto_p and apto_m == apto_p:
                        score = 100
                    elif (conf_m >= 80 and conf_p < 80) or (conf_p >= 80 and conf_m < 80):
                        score = 80
                    elif conf_m < 80 and conf_p < 80:
                        score = 60
                elif diff_dias == 1:
                    # Desfase de 1 día (ej: pago en Convenio/PSE en la noche que entra al Extracto al día siguiente)
                    if conf_m >= 85 and conf_p >= 85 and apto_m and apto_p and apto_m == apto_p:
                        score = 70

                if score > best_score:
                    best_score = score
                    best_idx = m_idx
                    best_diff_dias = diff_dias

            if best_idx >= 0:
                m = merged[best_idx]
                duplicados_unificados += 1
                m["_fuentes_ids"].add(fid)
                if fname not in m["fuentes"]:
                    m["fuentes"].append(fname)
                if tipo_f not in m["tipos_fuente"]:
                    m["tipos_fuente"].append(tipo_f)

                # Si el archivo entrante tiene mejor identificación, promover sus datos
                conf_m = int(m.get("confianza") or 0)
                if (conf_p > conf_m) or (conf_p == conf_m and not m.get("apto") and p.get("apto")):
                    for k_up in (
                        "apto", "bloq", "propietario", "confianza", "color",
                        "criterio", "sugerencias", "ident", "destino", "imputacion"
                    ):
                        m[k_up] = p.get(k_up)

                # Conservar la fecha más temprana si hubo desfase de 1 día entre Convenio y Extracto
                if best_diff_dias == 1 and dt_p is not None and m["_dt"] is not None and dt_p < m["_dt"]:
                    m["_dt"] = dt_p
                    m["fecha"] = p.get("fecha")
                    m["aa"] = p.get("aa")
                    m["mes"] = p.get("mes")
                    m["dia"] = p.get("dia")

                # Enriquecer descripción / referencia sin repetir texto idéntico
                desc_m = str(m.get("descripcion") or "").strip()
                desc_p = str(p.get("descripcion") or "").strip()
                if desc_p and desc_p.upper() not in desc_m.upper():
                    if len(desc_p) > len(desc_m) and conf_p >= conf_m:
                        m["descripcion"] = desc_p
                    elif len(desc_m) < 90:
                        m["descripcion"] = f"{desc_m} | {desc_p}"[:140]
                    m["concepto_adicional"] = m["descripcion"][:60]

                ref_m = str(m.get("referencia") or "").strip()
                ref_p = str(p.get("referencia") or "").strip()
                if ref_p and ref_p.upper() not in ref_m.upper():
                    m["referencia"] = f"{ref_m} / {ref_p}"[:100] if ref_m else ref_p[:100]

                # Combinar referencia1 y referencia2 entre Movimientos + Extracto + Convenio
                r1_m = str(m.get("referencia1") or "").strip()
                r1_p = str(p.get("referencia1") or "").strip()
                if r1_p and r1_p.upper() not in r1_m.upper():
                    m["referencia1"] = f"{r1_m} | {r1_p}"[:80] if r1_m else r1_p[:80]

                r2_m = str(m.get("referencia2") or "").strip()
                r2_p = str(p.get("referencia2") or "").strip()
                if r2_p and r2_p.upper() not in r2_m.upper():
                    m["referencia2"] = f"{r2_m} | {r2_p}"[:80] if r2_m else r2_p[:80]
            else:
                nuevo = dict(p)
                nuevo["_fuentes_ids"] = {fid}
                nuevo["_dt"] = dt_p
                nuevo["fuentes"] = [fname]
                nuevo["tipos_fuente"] = [tipo_f]
                merged.append(nuevo)

    # SEGUNDA PASADA DE VERIFICACIÓN CRUZADA POST-FUSIÓN MULTIFUENTE:
    # Cuando un pago se unificó entre 2 o 3 archivos (ej: Extracto + Movimientos + Convenio),
    # ahora tiene descripcion + referencia1 + referencia2 combinadas; volver a cruzarlo
    # contra MMxxxx (NOM, CC_NIT, NOMINQ, CLAVE, REFER) para confirmar o detectar conflictos.
    if len(ordenados) > 1 and merged:
        txs_recheck = [
            {
                "fecha": m.get("fecha", ""),
                "aa": m.get("aa", ""),
                "mes": m.get("mes", ""),
                "dia": m.get("dia", ""),
                "descripcion": m.get("descripcion", ""),
                "referencia": m.get("referencia", ""),
                "referencia1": m.get("referencia1", ""),
                "referencia2": m.get("referencia2", ""),
                "texto_completo": quitar_tildes(
                    f"{m.get('descripcion', '')} {m.get('referencia1', '')} {m.get('referencia2', '')} {m.get('referencia', '')}"
                ),
                "valor": float(m.get("valor") or 0.0),
                "valorFmt": m.get("valorFmt", ""),
            }
            for m in merged
        ]
        recheck = conciliar_extracto_con_edificio(txs_recheck, datos_edificio)
        recheck_pagos = recheck.get("pagos") or []
        if len(recheck_pagos) == len(merged):
            for m, rp in zip(merged, recheck_pagos):
                if len(m.get("_fuentes_ids") or ()) > 1:
                    # Promover resultado re-verificado si mejora confianza o detecta conflicto real
                    if (
                        int(rp.get("confianza") or 0) > int(m.get("confianza") or 0)
                        or "Conflicto:" in str(rp.get("criterio") or "")
                        or "Verificación múltiple:" in str(rp.get("criterio") or "")
                    ):
                        for k_up in (
                            "apto", "bloq", "propietario", "confianza", "color",
                            "criterio", "sugerencias", "ident", "destino", "imputacion"
                        ):
                            m[k_up] = rp.get(k_up)

    # Ordenar cronológicamente y limpiar campos internos
    merged.sort(key=lambda x: (str(x.get("fecha") or ""), str(x.get("apto") or "ZZZZ"), float(x.get("valor") or 0)))

    total_recaudado = 0.0
    count_verde = 0
    count_amarillo = 0
    count_rojo = 0

    for i, m in enumerate(merged):
        m.pop("_fuentes_ids", None)
        m.pop("_dt", None)
        m["id"] = f"pago_{i+1}"
        m["indice"] = i + 1
        total_recaudado += float(m.get("valor") or 0.0)
        col = m.get("color")
        if col == "verde":
            count_verde += 1
        elif col == "amarillo":
            count_amarillo += 1
        else:
            count_rojo += 1

    base_res = ordenados[0]["resultado"]
    total_final = len(merged)

    return {
        "status": "success",
        "codigo_edificio": base_res.get("codigo_edificio", str(datos_edificio.get("codigo", "")).replace("cj_", "").strip()),
        "edificio": base_res.get("edificio", datos_edificio.get("edificio", {})),
        "unidades": base_res.get("unidades", []),
        "total_transacciones": total_final,
        "total_leidos_brutos": total_leidos_brutos,
        "duplicados_unificados": duplicados_unificados,
        "total_archivos": len(resumen_archivos),
        "archivos_procesados": resumen_archivos,
        "banco_detectado": " + ".join(bancos_detectados) if bancos_detectados else "Extracto Bancario",
        "formato_detectado": " + ".join(formatos_detectados),
        "descartados_banco": descartados_total,
        "total_recaudado": total_recaudado,
        "total_recaudado_fmt": f"${total_recaudado:,.0f}".replace(",", "."),
        "metricas": {
            "verdes": count_verde,
            "amarillos": count_amarillo,
            "rojos": count_rojo,
            "porcentaje_identificado": round((count_verde / total_final * 100), 1) if total_final else 0,
        },
        "pagos": merged,
    }


# ==============================================================================
# IMPUTACIÓN DE PAGOS SEGÚN LEY 675 / DBPLUS
# ==============================================================================
def imputar_pago_ley675(valor_pago: float, unidad_info: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """
    Distribuye el dinero en el orden normativo de la Ley 675:
    1. Intereses de mora -> 2. Multas -> 3. Extra -> 4. Otros -> 5. Servicios/Notas -> 6. Admón
    """
    if not unidad_info:
        return {
            "admon": valor_pago, "interes": 0.0, "otros": 0.0, "extra": 0.0,
            "multa": 0.0, "ser_pub": 0.0, "ser_serv": 0.0, "notas_dc": 0.0
        }

    u = normalizar_unidad_dbplus(unidad_info)
    remanente = float(valor_pago)

    def cobrar(deuda: float) -> Tuple[float, float]:
        nonlocal remanente
        if remanente <= 0 or deuda <= 0:
            return 0.0, remanente
        pago = min(remanente, deuda)
        remanente -= pago
        return pago, remanente

    p_int, _ = cobrar(u["interes"])
    p_mul, _ = cobrar(u["multa"])
    p_ext, _ = cobrar(u["extra"])
    p_otr, _ = cobrar(u["otros"])
    p_sp, _ = cobrar(u["ser_pub"])
    p_ss, _ = cobrar(u["ser_serv"])
    p_nd, _ = cobrar(u["notas_dc"])
    p_adm = remanente

    return {
        "interes": round(p_int, 2),
        "multa": round(p_mul, 2),
        "extra": round(p_ext, 2),
        "otros": round(p_otr, 2),
        "ser_pub": round(p_sp, 2),
        "ser_serv": round(p_ss, 2),
        "notas_dc": round(p_nd, 2),
        "admon": round(p_adm, 2)
    }


# ==============================================================================
# GENERADOR OFICIAL DE PLANILLA.XLSM Y PLANILLA PARA ENTRADA DE PAGOS (.XLSX)
# ==============================================================================
def _buscar_plantilla_planilla_xlsm() -> Optional[str]:
    """Localiza el archivo maestro PLANILLA.xlsm en el portal o raíz del proyecto."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidatos = [
        os.path.join(here, "PLANILLA.xlsm"),
        os.path.join(os.path.abspath("."), "PLANILLA.xlsm"),
        os.path.join(os.path.dirname(here), "PLANILLA.xlsm"),
    ]
    for c in candidatos:
        if os.path.exists(c) and os.path.isfile(c):
            return c
    return None


def _copiar_estilo_celda(src, dst):
    if src.has_style:
        dst.font = copy.copy(src.font)
        dst.fill = copy.copy(src.fill)
        dst.border = copy.copy(src.border)
        dst.alignment = copy.copy(src.alignment)
        dst.number_format = src.number_format


def _normalizar_clave_apto(bloq: str, apto: str) -> str:
    b = str(bloq or "00").strip().upper()
    a = str(apto or "").strip().upper()
    if a.isdigit():
        a = a.zfill(4)
    if b.isdigit():
        b = b.zfill(2)
    return f"{b}|{a}"


def _construir_bloque_nov_plan_en_resultado(
    ws,
    start_row: int,
    recibos_adicionales: List[Dict[str, Any]],
    ws_nov_template=None,
    total_filas_nov: int = 60
):
    """
    Agrega al final de la hoja 'Resultado' el bloque oficial
    'ANOTACIONES PARA RECIBOS DE CAJA ADICIONALES' (idéntico a NOV_PLAN de PLANILLA.xlsm)
    y pre-diligencia los pagos en suspenso o recibos adicionales.
    """
    font_title = Font(name="Arial", size=11, bold=True, color="000000")
    font_hdr = Font(name="Arial", size=10, bold=True, color="000000")
    font_data = Font(name="Arial", size=10, bold=False, color="000000")
    fill_hdr = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    fill_title = PatternFill(start_color="BDD7EE", end_color="BDD7EE", fill_type="solid")
    thin = Side(style="thin", color="808080")
    border_cell = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Fila de título
    ws.merge_cells(start_row=start_row, start_column=1, end_row=start_row, end_column=20)
    c_tit = ws.cell(row=start_row, column=1, value="ANOTACIONES PARA RECIBOS DE CAJA ADICIONALES")
    c_tit.font = font_title
    c_tit.fill = fill_title
    c_tit.alignment = Alignment(horizontal="center", vertical="center")
    for col_i in range(1, 21):
        ws.cell(row=start_row, column=col_i).border = border_cell

    # Fila de encabezados
    hdr_row = start_row + 1
    ws.merge_cells(start_row=hdr_row, start_column=4, end_row=hdr_row, end_column=8)
    ws.merge_cells(start_row=hdr_row, start_column=15, end_row=hdr_row, end_column=20)
    hdrs = [
        (1, "No."), (2, "Bloque"), (3, "Apto. "), (4, "Nombre"),
        (9, "Día"), (10, "Valor"), (15, "Concepto del Recibo de Caja (Ej. Salón Social)")
    ]
    for col_i in range(1, 21):
        cell = ws.cell(row=hdr_row, column=col_i)
        cell.fill = fill_hdr
        cell.font = font_hdr
        cell.border = border_cell
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for col_i, txt in hdrs:
        ws.cell(row=hdr_row, column=col_i, value=txt)

    filas_a_crear = max(total_filas_nov, len(recibos_adicionales))
    for i in range(filas_a_crear):
        r = hdr_row + 1 + i
        ws.merge_cells(start_row=r, start_column=4, end_row=r, end_column=8)
        ws.merge_cells(start_row=r, start_column=15, end_row=r, end_column=20)
        ws.cell(row=r, column=1, value=i + 1).alignment = Alignment(horizontal="center")

        if i < len(recibos_adicionales):
            rec = recibos_adicionales[i]
            ws.cell(row=r, column=2, value=str(rec.get("bloq") or "00")).alignment = Alignment(horizontal="center")
            ws.cell(row=r, column=3, value=str(rec.get("apto") or "")).alignment = Alignment(horizontal="center")
            ws.cell(row=r, column=4, value=str(rec.get("propietario") or "PAGO NO IDENTIFICADO")[:45])
            ws.cell(row=r, column=9, value=str(rec.get("dia") or "")).alignment = Alignment(horizontal="center")
            c_v = ws.cell(row=r, column=10, value=float(rec.get("valor") or 0))
            c_v.number_format = "#,##0_ ;[Red]\\-#,##0\\ "
            concepto = str(rec.get("concepto_adicional") or rec.get("descripcion") or "Pago bancario por identificar")[:75]
            ws.cell(row=r, column=15, value=concepto)

        for col_i in range(1, 21):
            c = ws.cell(row=r, column=col_i)
            c.font = font_data
            c.border = border_cell

    # También llenar la hoja NOV_PLAN si existe (en formato .xlsm)
    if ws_nov_template is not None:
        for i, rec in enumerate(recibos_adicionales[:60]):
            r = 3 + i
            ws_nov_template.cell(row=r, column=2, value=str(rec.get("bloq") or "00"))
            ws_nov_template.cell(row=r, column=3, value=str(rec.get("apto") or ""))
            ws_nov_template.cell(row=r, column=4, value=str(rec.get("propietario") or "PAGO NO IDENTIFICADO")[:45])
            ws_nov_template.cell(row=r, column=9, value=str(rec.get("dia") or ""))
            c_v = ws_nov_template.cell(row=r, column=10, value=float(rec.get("valor") or 0))
            c_v.number_format = "#,##0_ ;[Red]\\-#,##0\\ "
            concepto = str(rec.get("concepto_adicional") or rec.get("descripcion") or "Pago bancario por identificar")[:75]
            ws_nov_template.cell(row=r, column=15, value=concepto)


def generar_planilla_pagos_excel(
    pagos_confirmados: List[Dict[str, Any]],
    datos_edificio: Dict[str, Any],
    ruta_salida: str,
    formato: str = "xlsm",
    mes_nombre: Optional[str] = None,
    anio: Optional[int] = None,
    dia_default: Optional[str] = None,
    planilla_base_bytes: Optional[bytes] = None
) -> Dict[str, Any]:
    """
    Genera la Planilla Oficial de Pagos de Lefacturamos (PLANILLA.xlsm con macros VBA
    o PLANILLA PARA ENTRADA DE PAGOS .xlsx) inyectando automáticamente todos los pagos
    identificados de los copropietarios en Valor Pagos 1..5 / Fecha Pago 1..5.

    Si se provee `planilla_base_bytes`, abre esa planilla del mes y rellena directamente
    las celdas de pagos de cada apartamento sin alterar su estructura ni sus fórmulas.
    """
    os.makedirs(os.path.dirname(os.path.abspath(ruta_salida)), exist_ok=True)
    formato_norm = "xlsm" if str(formato or "").lower().strip() == "xlsm" else "xlsx"
    keep_vba = (formato_norm == "xlsm")

    edificio = datos_edificio.get("edificio", {}) or {}
    clean_cod = str(datos_edificio.get("codigo") or edificio.get("codigo") or "").replace("cj_", "").strip()
    nom_edif = str(edificio.get("nombre") or f"EDIFICIO {clean_cod}").upper().strip()

    unidades = [
        normalizar_unidad_dbplus(u)
        for u in (datos_edificio.get("unidades") or [])
        if (u.get("apto") or u.get("unidad"))
    ]

    # Filtrar solo pagos activos (incluir != False)
    pagos_activos = [p for p in pagos_confirmados if p.get("incluir", True) is not False and float(p.get("valor") or 0) > 0]

    # Determinar mes, año y día más frecuente de los pagos si no fueron especificados
    now = datetime.datetime.now()
    if not anio:
        anios_p = [int(p["aa"]) for p in pagos_activos if str(p.get("aa", "")).isdigit()]
        anio = max(set(anios_p), key=anios_p.count) if anios_p else now.year
    if not mes_nombre:
        meses_p = [int(p["mes"]) for p in pagos_activos if str(p.get("mes", "")).isdigit() and 1 <= int(p["mes"]) <= 12]
        m_idx = max(set(meses_p), key=meses_p.count) if meses_p else now.month
        mes_nombre = MESES_ES[m_idx - 1]
    else:
        mes_nombre = quitar_tildes(mes_nombre)

    if not dia_default:
        dias_p = [str(int(p["dia"])).zfill(2) for p in pagos_activos if str(p.get("dia", "")).isdigit()]
        dia_default = max(set(dias_p), key=dias_p.count) if dias_p else str(now.day).zfill(2)
    else:
        dia_default = str(dia_default).strip()

    # Agrupar pagos asignados por unidad (ordenados cronológicamente) y separar recibos adicionales / suspenso
    pagos_por_unidad: Dict[str, List[Dict[str, Any]]] = {}
    pagos_por_apto_solo: Dict[str, List[Dict[str, Any]]] = {}
    recibos_adicionales: List[Dict[str, Any]] = []

    for p in sorted(pagos_activos, key=lambda x: str(x.get("fecha") or "")):
        apto_p = str(p.get("apto") or "").strip().upper()
        bloq_p = str(p.get("bloq") or "00").strip().upper()
        destino = str(p.get("destino") or ("planilla" if apto_p else "novedad")).lower()

        if destino == "novedad" or not apto_p:
            recibos_adicionales.append(p)
            continue

        k_comp = _normalizar_clave_apto(bloq_p, apto_p)
        k_apto = apto_p.zfill(4) if apto_p.isdigit() else apto_p
        pagos_por_unidad.setdefault(k_comp, []).append(p)
        pagos_por_apto_solo.setdefault(k_apto, []).append(p)

    # ==========================================================================
    # MODO A: INYECTAR SOBRE UNA PLANILLA VACÍA SUBIDA POR EL USUARIO
    # ==========================================================================
    if planilla_base_bytes:
        wb = openpyxl.load_workbook(io.BytesIO(planilla_base_bytes), keep_vba=keep_vba)
        ws = wb["Resultado"] if "Resultado" in wb.sheetnames else wb.active
        usados_keys = set()
        pagos_insertados = 0
        unidades_con_pago = 0
        row_anotaciones = None

        for r in range(6, ws.max_row + 1):
            c_a = ws.cell(r, 1).value
            c_b = ws.cell(r, 2).value
            c_a_up = quitar_tildes(str(c_a or ""))
            if "ANOTACIONES" in c_a_up:
                row_anotaciones = r
                break
            if c_b is None or str(c_b).strip() == "":
                continue
            bloq_r = str(c_a if c_a is not None else "00").strip().upper()
            apto_r = str(c_b).strip().upper()
            k_comp = _normalizar_clave_apto(bloq_r, apto_r)
            k_apto = apto_r.zfill(4) if apto_r.isdigit() else apto_r

            lista_p = None
            if k_comp in pagos_por_unidad and k_comp not in usados_keys:
                lista_p = pagos_por_unidad[k_comp]
                usados_keys.add(k_comp)
                usados_keys.add(k_apto)
            elif k_apto in pagos_por_apto_solo and k_apto not in usados_keys:
                lista_p = pagos_por_apto_solo[k_apto]
                usados_keys.add(k_apto)

            # Limpiar siempre los 5 slots de pagos previos de la fila antes de inyectar:
            # los que no tienen pago quedan con Fecha Pago = 0 (nunca fecha por defecto)
            slots = [(6, 7), (8, 9), (10, 11), (12, 13), (14, 15)]
            for idx_s, (col_v, col_f) in enumerate(slots):
                ws.cell(r, col_v, value=(0 if idx_s == 0 else None))
                ws.cell(r, col_f, value=0)

            if not lista_p:
                continue

            unidades_con_pago += 1
            slot_idx = 0

            extras_desborde = []
            for p_item in lista_p:
                val_p = round(float(p_item.get("valor") or 0), 2)
                dia_raw = str(p_item.get("dia", "")).strip()
                dia_p = int(dia_raw) if dia_raw.isdigit() else (int(dia_default) if str(dia_default).isdigit() else 0)
                if slot_idx < 4 or (slot_idx == 4 and len(lista_p) <= 5):
                    col_v, col_f = slots[slot_idx]
                    ws.cell(r, col_v, value=val_p)
                    ws.cell(r, col_f, value=dia_p)
                    slot_idx += 1
                    pagos_insertados += 1
                else:
                    extras_desborde.append((val_p, dia_p))

            if extras_desborde:
                suma_ext = sum(v for v, _ in extras_desborde)
                ult_dia = extras_desborde[-1][1]
                col_v, col_f = slots[4]
                prev_v = limpiar_valor_moneda(ws.cell(r, col_v).value)
                ws.cell(r, col_v, value=round(prev_v + suma_ext, 2))
                ws.cell(r, col_f, value=ult_dia)
                pagos_insertados += len(extras_desborde)
                nota_prev = str(ws.cell(r, 21).value or "").strip()
                detalle_ext = ", ".join(f"${v:,.0f} (día {d})" for v, d in extras_desborde)
                ws.cell(r, 21, value=f"{nota_prev} | Pagos agrupados en Pago 5: {detalle_ext}".strip(" |"))

        # Insertar recibos adicionales / no identificados en la tabla inferior si existe
        if recibos_adicionales and row_anotaciones:
            first_nov_r = row_anotaciones + 2
            nov_idx = 0
            for r in range(first_nov_r, ws.max_row + 1):
                if nov_idx >= len(recibos_adicionales):
                    break
                if limpiar_valor_moneda(ws.cell(r, 10).value) > 0:
                    continue
                rec = recibos_adicionales[nov_idx]
                ws.cell(r, 2, value=str(rec.get("bloq") or "00"))
                ws.cell(r, 3, value=str(rec.get("apto") or ""))
                ws.cell(r, 4, value=str(rec.get("propietario") or "PAGO NO IDENTIFICADO")[:45])
                ws.cell(r, 9, value=str(rec.get("dia") or dia_default))
                ws.cell(r, 10, value=float(rec.get("valor") or 0))
                ws.cell(r, 15, value=str(rec.get("concepto_adicional") or rec.get("descripcion") or "")[:75])
                nov_idx += 1

        wb.save(ruta_salida)
        wb.close()
        return {
            "ruta": ruta_salida,
            "nombre_archivo": os.path.basename(ruta_salida),
            "formato": formato_norm,
            "modo": "planilla_base",
            "unidades_total": len(unidades),
            "unidades_con_pago": unidades_con_pago,
            "pagos_en_planilla": pagos_insertados,
            "recibos_adicionales": len(recibos_adicionales),
            "total_recaudado": sum(float(p.get("valor") or 0) for p in pagos_activos)
        }

    # ==========================================================================
    # MODO B: GENERAR DESDE LA PLANTILLA OFICIAL PLANILLA.XLSM
    # ==========================================================================
    tpl_path = _buscar_plantilla_planilla_xlsm()
    if tpl_path:
        wb = openpyxl.load_workbook(tpl_path, keep_vba=keep_vba)
    else:
        wb = openpyxl.Workbook()
        wb.active.title = "Resultado"

    ws = wb["Resultado"] if "Resultado" in wb.sheetnames else wb.active
    ws_nov = wb["NOV_PLAN"] if ("NOV_PLAN" in wb.sheetnames and formato_norm == "xlsm") else None

    # Si es formato .xlsx (igual a PLANILLA PARA ENTRADA DE PAGOS mensual), dejar solo la hoja Resultado
    if formato_norm == "xlsx":
        for sname in list(wb.sheetnames):
            if sname != ws.title:
                del wb[sname]

    # Encabezados de la hoja Resultado (exactos a PLANILLA.xlsm)
    ws["A1"] = f"{nom_edif} --PLANILLA PAGOS Y NOVEDADES MES DE {mes_nombre} DE {anio}"
    ws["A1"].font = Font(name="Arial", size=14, bold=True, color="000000")
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")

    ws["Q1"] = "(Las notas crédito van con signo negativo)"
    ws["Q2"] = "            Abajo: hacer novedades de Recibos de Caja"
    ws["A3"] = "Código"
    ws["B3"] = int(clean_cod) if clean_cod.isdigit() else clean_cod
    ws["B3"].font = Font(name="Arial", size=11, bold=True)
    ws["B3"].alignment = Alignment(horizontal="center")
    ws["D3"] = "Fecha Pago"
    ws["E3"] = int(dia_default) if str(dia_default).isdigit() else dia_default
    ws["E3"].font = Font(name="Arial", size=11, bold=True)
    ws["E3"].alignment = Alignment(horizontal="center")

    # Asegurar encabezados en Fila 5 si no había plantilla
    headers_r5 = [
        "Bloque", "Apto. ", "Nº Fac", "Coeficiente", "Valor Facturado",
        "Valor Pagos 1", "Fecha Pago 1", "Valor Pagos 2", "Fecha Pago 2",
        "Valor Pagos 3", "Fecha Pago 3", "Valor Pagos 4", "Fecha Pago 4",
        "Valor Pagos 5", "Fecha Pago 5", "Total Pagos", "Valor descto.",
        "Notas Db (+)", "Notas Cr (-)", "Saldos Pendientes",
        "Novedades para cambios de nombres, correos y otros cambios",
        "Novedades para otros cobros", "Novedades para otros cobros",
        "Novedades para otros cobros", "Novedades para otros cobros",
        "Novedades para otros cobros"
    ]
    for ci, h_txt in enumerate(headers_r5, 1):
        c_h = ws.cell(row=5, column=ci)
        if not c_h.value:
            c_h.value = h_txt
            c_h.font = Font(name="Arial", size=10, bold=True)
            c_h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Estilos consistentes con las planillas oficiales de Lefacturamos
    font_row = Font(name="Arial", size=10, bold=False, color="000000")
    font_row_bold = Font(name="Arial", size=10, bold=True, color="000000")
    font_total = Font(name="Arial", size=10, bold=True, color="000000")
    fill_pago_col = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    fill_total = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    thin = Side(style="thin", color="BFBFBF")
    border_data = Border(left=thin, right=thin, top=thin, bottom=thin)
    num_fmt_money = "#,##0_ ;[Red]\\-#,##0\\ "
    num_fmt_coef = "0.000"

    # Si no existen unidades cargadas del edificio, construirlas a partir de los aptos asignados
    if not unidades:
        vistos = set()
        for p in pagos_activos:
            a = str(p.get("apto") or "").strip()
            b = str(p.get("bloq") or "00").strip()
            if a and (b, a) not in vistos:
                vistos.add((b, a))
                unidades.append(normalizar_unidad_dbplus({"bloq": b, "apto": a, "propietario": p.get("propietario", "")}))

    # Llenar filas de unidades a partir de fila 6
    start_unit_row = 6
    cur_row = start_unit_row
    usados_keys = set()
    pagos_insertados = 0
    unidades_con_pago = 0

    for u in unidades:
        bloq_u = u["bloq"]
        apto_u = u["apto"]
        fac_u = u["fac"]
        coef_u = float(u.get("coefNum") or 0.0)
        val_fac_u = round(float(u.get("totalFinal") or 0.0), 2)

        k_comp = _normalizar_clave_apto(bloq_u, apto_u)
        k_apto = apto_u.upper().zfill(4) if apto_u.isdigit() else apto_u.upper()

        lista_p = None
        if k_comp in pagos_por_unidad and k_comp not in usados_keys:
            lista_p = pagos_por_unidad[k_comp]
            usados_keys.add(k_comp)
            usados_keys.add(k_apto)
        elif k_apto in pagos_por_apto_solo and k_apto not in usados_keys:
            lista_p = pagos_por_apto_solo[k_apto]
            usados_keys.add(k_apto)

        ws.cell(cur_row, 1, value=bloq_u).alignment = Alignment(horizontal="center")
        ws.cell(cur_row, 2, value=apto_u).alignment = Alignment(horizontal="center")
        c_fac = ws.cell(cur_row, 3, value=int(fac_u) if str(fac_u).isdigit() else (fac_u or ""))
        c_fac.alignment = Alignment(horizontal="center")
        c_coef = ws.cell(cur_row, 4, value=coef_u)
        c_coef.number_format = num_fmt_coef
        c_vfac = ws.cell(cur_row, 5, value=val_fac_u)
        c_vfac.number_format = num_fmt_money

        # Fechas sin pago siempre en 0 (solo llevan día los abonos reales registrados)
        for col_f_def in (7, 9, 11, 13, 15):
            cf = ws.cell(cur_row, col_f_def, value=0)
            cf.alignment = Alignment(horizontal="center")

        if lista_p:
            unidades_con_pago += 1
            slots = [(6, 7), (8, 9), (10, 11), (12, 13), (14, 15)]
            if len(lista_p) <= 5:
                for i_p, p_item in enumerate(lista_p):
                    col_v, col_f = slots[i_p]
                    val_p = round(float(p_item.get("valor") or 0), 2)
                    dia_raw = str(p_item.get("dia", "")).strip()
                    dia_p = int(dia_raw) if dia_raw.isdigit() else (int(dia_default) if str(dia_default).isdigit() else 0)
                    cv = ws.cell(cur_row, col_v, value=val_p)
                    cv.number_format = num_fmt_money
                    cv.fill = fill_pago_col
                    ws.cell(cur_row, col_f, value=dia_p).alignment = Alignment(horizontal="center")
                    pagos_insertados += 1
            else:
                # Primeros 4 pagos individuales, el 5° agrupa el resto y deja nota en Col U
                for i_p in range(4):
                    col_v, col_f = slots[i_p]
                    p_item = lista_p[i_p]
                    val_p = round(float(p_item.get("valor") or 0), 2)
                    dia_raw = str(p_item.get("dia", "")).strip()
                    dia_p = int(dia_raw) if dia_raw.isdigit() else (int(dia_default) if str(dia_default).isdigit() else 0)
                    cv = ws.cell(cur_row, col_v, value=val_p)
                    cv.number_format = num_fmt_money
                    cv.fill = fill_pago_col
                    ws.cell(cur_row, col_f, value=dia_p).alignment = Alignment(horizontal="center")
                    pagos_insertados += 1

                resto_p = lista_p[4:]
                suma_r = round(sum(float(x.get("valor") or 0) for x in resto_p), 2)
                ult_raw = str(resto_p[-1].get("dia", "")).strip()
                ult_d = int(ult_raw) if ult_raw.isdigit() else (int(dia_default) if str(dia_default).isdigit() else 0)
                cv5 = ws.cell(cur_row, 14, value=suma_r)
                cv5.number_format = num_fmt_money
                cv5.fill = fill_pago_col
                ws.cell(cur_row, 15, value=ult_d).alignment = Alignment(horizontal="center")
                pagos_insertados += len(resto_p)
                det = ", ".join(f"${float(x.get('valor') or 0):,.0f} (día {x.get('dia')})" for x in resto_p)
                ws.cell(cur_row, 21, value=f"Pago 5 agrupa {len(resto_p)} abonos: {det}")
        else:
            c_v1 = ws.cell(cur_row, 6, value=0)
            c_v1.number_format = num_fmt_money

        # Fórmulas oficiales: Col P (Total Pagos), Col Q (Valor descto.), Col T (Saldos Pendientes)
        c_totp = ws.cell(cur_row, 16, value=f"=F{cur_row}+H{cur_row}+J{cur_row}+L{cur_row}+N{cur_row}")
        c_totp.number_format = num_fmt_money
        c_desc = ws.cell(cur_row, 17, value=0)
        c_desc.number_format = num_fmt_money
        ws.cell(cur_row, 18).number_format = num_fmt_money
        ws.cell(cur_row, 19).number_format = num_fmt_money
        c_sal = ws.cell(cur_row, 20, value=f"=E{cur_row}-P{cur_row}+Q{cur_row}+R{cur_row}+S{cur_row}")
        c_sal.number_format = num_fmt_money

        for col_i in range(1, 27):
            cell = ws.cell(cur_row, col_i)
            cell.font = font_row_bold if col_i in (1, 2, 16, 20) else font_row
            cell.border = border_data
            if col_i in (6, 8, 10, 12, 14) and cell.number_format == "General":
                cell.number_format = num_fmt_money

        cur_row += 1

    last_unit_row = max(start_unit_row, cur_row - 1)

    # Fila buffer (idéntica a las planillas generadas por la macro CREA_PLAN)
    buf_row = last_unit_row + 1
    ws.cell(buf_row, 16, value=f"=F{buf_row}+H{buf_row}+J{buf_row}+L{buf_row}+N{buf_row}").number_format = num_fmt_money
    ws.cell(buf_row, 20, value=f"=E{buf_row}-P{buf_row}+Q{buf_row}+R{buf_row}+S{buf_row}").number_format = num_fmt_money

    # Fila de Totales con fórmulas vivas SUM
    tot_row = buf_row + 1
    ws.cell(tot_row, 1, value="TOTALES").font = font_total
    for col_i, col_let in [
        (4, "D"), (5, "E"), (6, "F"), (8, "H"), (10, "J"),
        (12, "L"), (14, "N"), (16, "P"), (17, "Q"), (18, "R"), (19, "S"), (20, "T")
    ]:
        c_sum = ws.cell(tot_row, col_i, value=f"=SUM({col_let}{start_unit_row}:{col_let}{last_unit_row})")
        c_sum.font = font_total
        c_sum.number_format = num_fmt_coef if col_i == 4 else num_fmt_money

    for col_i in range(1, 21):
        c = ws.cell(tot_row, col_i)
        c.fill = fill_total
        c.border = border_data
        if c.font.bold is not True:
            c.font = font_total

    # Bloque inferior oficial: ANOTACIONES PARA RECIBOS DE CAJA ADICIONALES (NOV_PLAN)
    nov_start_row = tot_row + 2
    _construir_bloque_nov_plan_en_resultado(
        ws,
        start_row=nov_start_row,
        recibos_adicionales=recibos_adicionales,
        ws_nov_template=ws_nov,
        total_filas_nov=max(30, len(recibos_adicionales) + 10)
    )

    # Anchos de columna cómodos si no venían preconfigurados
    anchos = {
        "A": 9, "B": 10, "C": 9, "D": 12, "E": 15,
        "F": 15, "G": 10, "H": 15, "I": 10, "J": 15,
        "K": 10, "L": 15, "M": 10, "N": 15, "O": 10,
        "P": 15, "Q": 13, "R": 13, "S": 13, "T": 16, "U": 42
    }
    for col_l, width in anchos.items():
        cur_w = ws.column_dimensions[col_l].width
        if not cur_w or cur_w < width:
            ws.column_dimensions[col_l].width = width

    wb.save(ruta_salida)
    wb.close()

    return {
        "ruta": ruta_salida,
        "nombre_archivo": os.path.basename(ruta_salida),
        "formato": formato_norm,
        "modo": "plantilla_oficial",
        "unidades_total": len(unidades),
        "unidades_con_pago": unidades_con_pago,
        "pagos_en_planilla": pagos_insertados,
        "recibos_adicionales": len(recibos_adicionales),
        "total_recaudado": sum(float(p.get("valor") or 0) for p in pagos_activos)
    }


# ==============================================================================
# GENERADOR OFICIAL DE ARCHIVOS DBPLUS (BASEPAG, BASERC, BASELRC, EXCEL, PLANILLA)
# ==============================================================================
def generar_archivos_dbplus_pagos(
    pagos_confirmados: List[Dict[str, Any]],
    codigo_edificio: str,
    directorio_salida: Optional[str] = None,
    datos_edificio_override: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Genera los archivos oficiales de pagos en formato DBPlus (.DBF) y las Planillas:
    1. BASEPAG.DBF  (Todos los pagos)
    2. BASEPAG1.DBF (Pagos identificados)
    3. BASEPAG2.DBF (Pagos no identificados / en suspenso)
    4. BASERC.DBF   (Recibos de caja)
    5. BASELRC.DBF  (Listado oficial)
    6. CONCILIACION_BANCARIA_{codigo}.xlsx
    7. PLANILLA.xlsm (con macros VBA oficiales)
    8. PLANILLA PARA ENTRADA DE PAGOS -{codigo}-....xlsx
    """
    if datos_edificio_override:
        db_data = datos_edificio_override
    else:
        from dbplus_service import obtener_datos_dbplus_edificio
        db_data = obtener_datos_dbplus_edificio(codigo_edificio) or {}

    edificio = db_data.get("edificio", {}) or {}
    unidades = [normalizar_unidad_dbplus(u) for u in (db_data.get("unidades") or [])]
    map_u = {}
    for u in unidades:
        map_u[u["apto"]] = u
        if u["apto"].isdigit():
            map_u[u["apto"].zfill(4)] = u

    clean_cod = str(codigo_edificio).replace("cj_", "").strip()
    cod_2d = clean_cod[-2:].zfill(2)
    nom_edif = str(edificio.get("nombre") or f"EDIFICIO {clean_cod}").upper()
    nit_edif = str(edificio.get("nit") or "").strip()
    banco_edif = str(edificio.get("banco") or "").strip()
    email_edif = str(edificio.get("email") or "").strip()
    tel_digits = re.sub(r"[^0-9]", "", str(edificio.get("telefono", "0")))
    tel_edif = int(tel_digits) if tel_digits else 0

    if not directorio_salida:
        c_cand = f"C:/dbplus/{clean_cod}"
        if os.path.exists(c_cand) and os.path.isdir(c_cand):
            directorio_salida = c_cand
        else:
            directorio_salida = os.path.join(os.path.abspath("data"), "extractos", clean_cod)

    os.makedirs(directorio_salida, exist_ok=True)

    consecutivo_recibo = 3500
    regs_basepag = []
    regs_basepag1 = []
    regs_basepag2 = []
    regs_baserc = []
    regs_baselrc = []

    now = datetime.datetime.now()
    pagos_activos = [p for p in pagos_confirmados if p.get("incluir", True) is not False and float(p.get("valor") or 0) > 0]

    for p in pagos_activos:
        raw_apto = str(p.get("apto", "")).strip()
        apto = raw_apto.zfill(4) if raw_apto.isdigit() else (raw_apto[:4] if raw_apto else "0000")
        bloq = str(p.get("bloq", "00")).strip().zfill(2)
        clave = f"{cod_2d}{bloq}{apto}"
        valor = float(p.get("valor", 0.0))
        aa = str(p.get("aa") or now.year)
        mes_pag = str(p.get("mes") or now.month)
        dia_pag = str(p.get("dia") or now.day)
        destino = str(p.get("destino") or "planilla").lower()
        ident = "1" if (destino != "novedad" and raw_apto and apto != "0000") else "N"

        u_info = map_u.get(raw_apto) or map_u.get(apto) or {}
        fac_raw = u_info.get("fac") or 0
        fac = int(fac_raw) if str(fac_raw).isdigit() else 0
        nom_prop = (p.get("propietario") or u_info.get("propietario") or (f"PROPIETARIO APTO {apto}" if ident == "1" else "PAGO NO IDENTIFICADO")).upper()[:30]
        email_prop = (u_info.get("email") or "")[:60]
        dir_apto = f"APTO-{apto} Bloque {bloq}"[:30]

        imp = p.get("imputacion") or imputar_pago_ley675(valor, u_info)
        admon_pag = float(imp.get("admon", valor if ident == "1" else 0.0))
        inter_pag = float(imp.get("interes", 0.0))
        otros_pag = float(imp.get("otros", 0.0))
        extra_pag = float(imp.get("extra", 0.0))
        multa_pag = float(imp.get("multa", 0.0))
        serpu_pag = float(imp.get("ser_pub", 0.0))
        servi_pag = float(imp.get("ser_serv", 0.0))
        ndnc_pag = float(imp.get("notas_dc", 0.0))
        total_imp = admon_pag + inter_pag + otros_pag + extra_pag + multa_pag + serpu_pag + servi_pag + ndnc_pag

        m_int = int(mes_pag) if str(mes_pag).isdigit() else now.month
        mes_nombre = MESES_ES[m_int - 1] if 1 <= m_int <= 12 else "DEL MES"
        mes_titulo = f"{mes_nombre} DE {aa}"

        rec_pag = {
            "CODIGO": clean_cod,
            "COD": cod_2d,
            "BLOQ": bloq,
            "APTO": apto,
            "CLAVE": clave,
            "FAC": fac,
            "AA": aa,
            "MESPAG": mes_pag,
            "DIAPAG": dia_pag,
            "VALOR": valor,
            "TOTAL": total_imp if ident == "1" else 0,
            "IDENT": ident,
            "ADMONPAG": admon_pag,
            "INTERPAG": inter_pag,
            "OTROSPAG": otros_pag,
            "EXTRAPAG": extra_pag,
            "MULTAPAG": multa_pag,
            "SERPUPAG": serpu_pag,
            "SERVIPAG": servi_pag,
            "NDNCPAG": ndnc_pag,
            "INT": 0,
            "DIAS": 0,
            "NOMURBAN": nom_edif[:45],
            "MESTITULO": mes_titulo[:20]
        }
        regs_basepag.append(rec_pag)

        if ident == "1":
            regs_basepag1.append(rec_pag)
        else:
            regs_basepag2.append(rec_pag)

        consecutivo_recibo += 1
        rec_rc = {
            "CODIGO": clean_cod,
            "COD": cod_2d,
            "BLOQ": bloq,
            "APTO": apto,
            "CLAVE": clave,
            "FAC": fac,
            "AA": int(aa) if str(aa).isdigit() else now.year,
            "MESPAG": m_int,
            "DIAPAG": int(dia_pag) if str(dia_pag).isdigit() else now.day,
            "PAGO": valor,
            "CONCEPTO": f"Pago/Abono del mes de {mes_nombre.capitalize()}"[:60],
            "IDENT": ident,
            "NUMRECI": consecutivo_recibo,
            "NOM": nom_prop,
            "DIREC": str(edificio.get("direccion") or "")[:50],
            "EMAIL": email_prop,
            "EMAIL1": "",
            "EMAIL2": "",
            "VALETRAS": numero_a_letras(int(round(valor))),
            "DIRAPTO": dir_apto,
            "NOMURBAN": nom_edif[:55],
            "NITURBAN": nit_edif[:11],
            "BANCO": banco_edif[:23],
            "EMAILURBAN": email_edif[:60],
            "TEL": tel_edif,
            "TIPO": "APTO"
        }
        regs_baserc.append(rec_rc)

        regs_baselrc.append({
            "CODIGO": clean_cod,
            "COD": cod_2d,
            "BLOQ": bloq,
            "APTO": apto,
            "CLAVE": clave,
            "FAC": fac,
            "AA": int(aa) if str(aa).isdigit() else now.year,
            "MESPAG": m_int,
            "DIAPAG": int(dia_pag) if str(dia_pag).isdigit() else now.day,
            "PAGO": valor,
            "CONCEPTO": "Pago/Abono del mes de"[:30],
            "IDENT": ident,
            "NUMRECI": consecutivo_recibo,
            "NOMURBAN": nom_edif[:55],
            "NOM": nom_prop,
            "DIRAPTO": dir_apto,
            "EMAIL": email_prop,
            "EMAIL1": "",
            "EMAIL2": "",
            "MESTITULO": mes_titulo[:20],
            "TIPO": "APTO"
        })

    # Guardar los archivos DBF
    p_basepag = os.path.join(directorio_salida, "BASEPAG.DBF")
    p_basepag1 = os.path.join(directorio_salida, "BASEPAG1.DBF")
    p_basepag2 = os.path.join(directorio_salida, "BASEPAG2.DBF")
    p_baserc = os.path.join(directorio_salida, "BASERC.DBF")
    p_baselrc = os.path.join(directorio_salida, "BASELRC.DBF")

    escribir_dbf_puro(p_basepag, CAMPOS_BASEPAG, regs_basepag)
    escribir_dbf_puro(p_basepag1, CAMPOS_BASEPAG, regs_basepag1)
    escribir_dbf_puro(p_basepag2, CAMPOS_BASEPAG, regs_basepag2)
    escribir_dbf_puro(p_baserc, CAMPOS_BASERC, regs_baserc)
    escribir_dbf_puro(p_baselrc, CAMPOS_BASELRC, regs_baselrc)

    # Generar Informe de Conciliación (.xlsx)
    stamp = now.strftime("%Y%m%d_%H%M")
    p_excel = os.path.join(directorio_salida, f"CONCILIACION_BANCARIA_{clean_cod}_{stamp}.xlsx")
    generar_excel_conciliacion(regs_basepag, regs_baserc, edificio, p_excel)

    # Generar Planilla Oficial (.xlsm y .xlsx)
    safe_edif = re.sub(r'[\\/*?:"<>|]', "", nom_edif)[:45].strip()
    p_planilla_xlsm = os.path.join(directorio_salida, f"PLANILLA_{clean_cod}_{stamp}.xlsm")
    p_planilla_xlsx = os.path.join(directorio_salida, f"PLANILLA PARA ENTRADA DE PAGOS -{clean_cod}- {safe_edif}.xlsx")

    ed_payload = {"codigo": clean_cod, "edificio": edificio, "unidades": unidades}
    res_xlsm = generar_planilla_pagos_excel(pagos_activos, ed_payload, p_planilla_xlsm, formato="xlsm")
    res_xlsx = generar_planilla_pagos_excel(pagos_activos, ed_payload, p_planilla_xlsx, formato="xlsx")

    return {
        "status": "success",
        "codigo": clean_cod,
        "directorio": directorio_salida,
        "total_pagos": len(regs_basepag),
        "identificados": len(regs_basepag1),
        "no_identificados": len(regs_basepag2),
        "total_valor": sum(r["VALOR"] for r in regs_basepag),
        "planilla_resumen": {
            "unidades_con_pago": res_xlsm["unidades_con_pago"],
            "pagos_en_planilla": res_xlsm["pagos_en_planilla"],
            "recibos_adicionales": res_xlsm["recibos_adicionales"]
        },
        "archivos": {
            "basepag": p_basepag,
            "basepag1": p_basepag1,
            "basepag2": p_basepag2,
            "baserc": p_baserc,
            "baselrc": p_baselrc,
            "excel": p_excel,
            "planilla_xlsm": p_planilla_xlsm,
            "planilla_xlsx": p_planilla_xlsx
        }
    }


def generar_excel_conciliacion(regs_basepag, regs_baserc, edificio, ruta_salida):
    """Genera un archivo Excel elegante con el resumen de la conciliación bancaria."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Conciliación Bancaria"
    ws.views.sheetView[0].showGridLines = True

    f_title = Font(name="Segoe UI", size=14, bold=True, color="1E293B")
    f_sub = Font(name="Segoe UI", size=10, bold=False, color="64748B")
    f_head = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    f_data = Font(name="Segoe UI", size=10, color="0F172A")
    f_bold = Font(name="Segoe UI", size=10, bold=True, color="0F172A")

    fill_header = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    fill_verde = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_rojo = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    border_thin = Border(
        left=Side(style='thin', color='E2E8F0'),
        right=Side(style='thin', color='E2E8F0'),
        top=Side(style='thin', color='E2E8F0'),
        bottom=Side(style='thin', color='E2E8F0')
    )

    ws["A1"] = "LEFACTURAMOS PLUS • CONCILIACIÓN DE EXTRACTO BANCARIO"
    ws["A1"].font = f_title
    ws["A2"] = f"Edificio: {edificio.get('nombre', '')} | NIT: {edificio.get('nit', '')} | Banco: {edificio.get('banco', '')} {edificio.get('cuenta', '')}"
    ws["A2"].font = f_sub

    headers = [
        "Recibo #", "Fecha", "Apto", "Propietario", "Valor Banco",
        "Admón", "Interés", "Otros", "Extra", "Multa", "Estado"
    ]
    for c_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=4, column=c_idx, value=h)
        cell.font = f_head
        cell.fill = fill_header
        cell.alignment = Alignment(horizontal="center", vertical="center")

    row_num = 5
    tot_val = 0.0
    tot_adm = 0.0
    tot_int = 0.0

    for idx, p in enumerate(regs_basepag):
        rc = regs_baserc[idx] if idx < len(regs_baserc) else {}
        ws.cell(row=row_num, column=1, value=rc.get("NUMRECI", "-")).alignment = Alignment(horizontal="center")
        ws.cell(row=row_num, column=2, value=f"{p['AA']}-{int(p['MESPAG']):02d}-{int(p['DIAPAG']):02d}").alignment = Alignment(horizontal="center")
        ws.cell(row=row_num, column=3, value=p["APTO"]).alignment = Alignment(horizontal="center")
        ws.cell(row=row_num, column=4, value=rc.get("NOM", "PAGO NO IDENTIFICADO"))

        for col_i, key_p in [(5, "VALOR"), (6, "ADMONPAG"), (7, "INTERPAG"), (8, "OTROSPAG"), (9, "EXTRAPAG"), (10, "MULTAPAG")]:
            c_v = ws.cell(row=row_num, column=col_i, value=p[key_p])
            c_v.number_format = "$#,##0"

        c_est = ws.cell(row=row_num, column=11, value="Identificado" if p["IDENT"] == "1" else "En Suspenso")
        c_est.alignment = Alignment(horizontal="center")
        c_est.fill = fill_verde if p["IDENT"] == "1" else fill_rojo

        for c_idx in range(1, 12):
            cell = ws.cell(row=row_num, column=c_idx)
            cell.font = f_data
            cell.border = border_thin

        tot_val += p["VALOR"]
        tot_adm += p["ADMONPAG"]
        tot_int += p["INTERPAG"]
        row_num += 1

    cell_tot_lbl = ws.cell(row=row_num, column=4, value="TOTAL CONCILIADO:")
    cell_tot_lbl.font = f_bold
    cell_tot_lbl.alignment = Alignment(horizontal="right")

    for col_i, tot_x in [(5, tot_val), (6, tot_adm), (7, tot_int)]:
        ct = ws.cell(row=row_num, column=col_i, value=tot_x)
        ct.font = f_bold
        ct.number_format = "$#,##0"

    for c_idx in range(1, 12):
        ws.cell(row=row_num, column=c_idx).fill = fill_total
        ws.cell(row=row_num, column=c_idx).border = border_thin

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 11)

    wb.save(ruta_salida)


def generar_plantilla_extracto_excel(ruta_destino: str):
    """Crea una plantilla modelo de movimientos bancarios con transacciones de ejemplo."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Movimientos Bancarios Modelo"
    ws.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")

    headers = ["Fecha", "Descripcion / Concepto", "Referencia / Documento", "Credito / Abono", "Saldo"]
    for c_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=c_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    ejemplos = [
        ("2026-11-19", "TRANSFERENCIA DE: CLAUDIA RODRIGUEZ", "80000302", 453900, 15450000),
        ("2026-11-16", "CONSIGNACION CORRESPONSAL BANCARIO", "0503", 310000, 15760000),
        ("2026-11-03", "PAGO PSE REF: ALVARO ANTONIO GONZALEZ", "80000403", 142100, 15902100),
        ("2026-11-10", "ABONO APTO 301 TRANSFERENCIA BANCOLOMBIA", "10203040", 449000, 16351100),
        ("2026-11-12", "CONSIGNACION EFECTIVO SUCURSAL BELLO", "009944", 250000, 16601100)
    ]
    for r_idx, ej in enumerate(ejemplos, 2):
        ws.cell(row=r_idx, column=1, value=ej[0]).alignment = Alignment(horizontal="center")
        ws.cell(row=r_idx, column=2, value=ej[1])
        ws.cell(row=r_idx, column=3, value=ej[2]).alignment = Alignment(horizontal="center")
        c_val = ws.cell(row=r_idx, column=4, value=ej[3])
        c_val.number_format = "$#,##0"
        c_sal = ws.cell(row=r_idx, column=5, value=ej[4])
        c_sal.number_format = "$#,##0"

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 14)

    wb.save(ruta_destino)
