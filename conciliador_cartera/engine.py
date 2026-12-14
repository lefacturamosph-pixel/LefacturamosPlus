#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Motor de Conciliación Bancaria, Cartera y Reportes Consolidados Lefacturamos
----------------------------------------------------------------------------
Realiza:
1. Conciliación entre 'BANCOLOMBIA' y 'DEUDA GENERAL' (ignorando Col H 'CODIGO/OBSERVACION').
2. Asignación de código de edificio en 'BANCOLOMBIA' Col I ('PERTENENCIA').
3. Asignación de fecha (Col Y 'DIAPAGO') y valor (Col Z 'VALORPAGO') en 'DEUDA GENERAL'.
4. Consulta del historial de deuda cronológico (del más viejo al más reciente) por edificio.
5. Generación del reporte consolidado con fórmulas en subtotales (azul claro) y total general (azul oscuro).
6. Resumen por CODIGO y NITURBAN ordenado ascendentemente por saldo.
"""

import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import re
import datetime
from typing import Dict, List, Any, Optional, Tuple, Callable
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


def parse_invoice_period(aamm: Any, dia: Any = "", vto: Any = "") -> Tuple[int, int]:
    """
    Determina el año y mes contable de la factura para validación cronológica.
    Ejemplos: '1708' -> (2017, 8), '2610' -> (2026, 10).
    Si aamm es anómalo, extrae el año y mes desde los campos de fecha de texto.
    """
    s = str(aamm or '').strip()
    if len(s) == 4 and s.isdigit():
        yy = int(s[:2])
        mm = int(s[2:])
        if 1 <= mm <= 12:
            return (2000 + yy, mm)
    # Extraer de dia o vto (ej. 'JULIO 31/2017' o 'MAYO 7/2018')
    text = f"{dia} {vto}".upper()
    months = {
        'ENERO': 1, 'FEBRERO': 2, 'MARZO': 3, 'ABRIL': 4, 'MAYO': 5, 'JUNIO': 6,
        'JULIO': 7, 'AGOSTO': 8, 'SEPTIEMBRE': 9, 'OCTUBRE': 10, 'NOVIEMBRE': 11, 'DICIEMBRE': 12
    }
    m_year = re.search(r'20\d\d', text)
    if m_year:
        yr = int(m_year.group(0))
        for m_name, m_num in months.items():
            if m_name in text:
                return (yr, m_num)
    return (2099, 12)


def normalize_clean_digits(val: Any) -> str:
    """Extrae solo dígitos para comparación de cuentas y NITs."""
    if val is None:
        return ""
    return re.sub(r'[^0-9]', '', str(val))


def format_date_str(val: Any) -> str:
    """Convierte fecha a formato año-mes-día (YYYY-MM-DD)."""
    if val is None:
        return ""
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.strftime('%Y-%m-%d')
    s = str(val).strip()
    # Si viene como YYYY-MM-DD HH:MM:SS
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        return s[:10]
    return s


def to_float(val: Any) -> float:
    """Convierte valores numéricos a float de manera segura."""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace('$', '').replace(' ', '').replace(',', '').strip()
    try:
        return float(s)
    except (ValueError, TypeError):
        return 0.0


def clean_str(val: Any) -> str:
    """Convierte un valor de celda a texto limpio preservando su formato original."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _cell_at(row: Tuple[Any, ...], idx: Optional[int]) -> Any:
    """Obtiene de forma segura el valor en idx dentro de una fila."""
    if idx is None or idx < 0 or idx >= len(row):
        return None
    return row[idx]


class CarteraEngine:
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.buildings: Dict[str, Dict[str, Any]] = {}  # cod -> metadata & invoices
        self.cta_to_cod: Dict[str, str] = {}
        self.nit_to_cod: Dict[str, str] = {}
        self.nom_patterns: List[Tuple[str, str]] = []  # (pattern, cod)
        self.bancolombia_rows: List[Dict[str, Any]] = []
        self.deuda_general_rows: List[Dict[str, Any]] = []
        self.deuda_headers: List[str] = []
        self.banco_headers: List[str] = []
        self.debt_sheet_name: str = "DEUDA GENERAL"
        self.debt_col_map: Dict[str, int] = {}
        self.historical_matches: Dict[Tuple[str, int], List[str]] = {}
        self.is_loaded = False

    def load_data(self, progress_callback: Optional[Callable[[str, float], None]] = None):
        """Carga en memoria las hojas requeridas del archivo Excel ('DEUDA GENERAL' o 'DEUDA 2017-2026', y 'BANCOLOMBIA')."""
        if progress_callback:
            progress_callback("Abriendo archivo Excel...", 0.05)

        wb = openpyxl.load_workbook(self.file_path, read_only=True, data_only=True)
        sheet_names = wb.sheetnames

        if 'DEUDA GENERAL' in sheet_names:
            self.debt_sheet_name = 'DEUDA GENERAL'
        elif 'DEUDA 2017-2026' in sheet_names:
            self.debt_sheet_name = 'DEUDA 2017-2026'
        else:
            wb.close()
            raise ValueError("El archivo no contiene la pestaña requerida ('DEUDA GENERAL' o 'DEUDA 2017-2026').")

        if 'BANCOLOMBIA' not in sheet_names:
            wb.close()
            raise ValueError("El archivo no contiene la pestaña requerida 'BANCOLOMBIA'.")

        has_d2 = 'DEUDA 2017-2026' in sheet_names

        # 1. Cargar DEUDA 2017-2026 si existe para enriquecer el historial de pagos
        self.historical_matches = {}
        if has_d2:
            if progress_callback:
                progress_callback("Cargando histórico verificado de pagos...", 0.15)
            ws_d2 = wb['DEUDA 2017-2026']
            d2_col_map: Dict[str, int] = {}
            for r_idx, row in enumerate(ws_d2.iter_rows(values_only=True)):
                if r_idx == 0:
                    d2_col_map = {
                        str(h or '').strip().upper(): idx
                        for idx, h in enumerate(row) if h is not None and str(h).strip()
                    }
                    continue
                cod_val = _cell_at(row, d2_col_map.get('CODIGO', 0))
                if not cod_val:
                    continue
                cod = clean_str(cod_val)
                dp = _cell_at(row, d2_col_map.get('DIAPAGO', 19))
                vp = _cell_at(row, d2_col_map.get('VALORPAGO', 20))
                if dp and vp:
                    fvp = to_float(vp)
                    if fvp > 0:
                        d_str = format_date_str(dp)
                        key = (d_str, round(fvp))
                        if key not in self.historical_matches:
                            self.historical_matches[key] = []
                        if cod not in self.historical_matches[key]:
                            self.historical_matches[key].append(cod)

        # 2. Cargar hoja principal de cartera ('DEUDA GENERAL' o 'DEUDA 2017-2026')
        if progress_callback:
            progress_callback(f"Cargando facturas de {self.debt_sheet_name}...", 0.35)

        ws_dg = wb[self.debt_sheet_name]
        self.deuda_general_rows = []
        self.buildings = {}
        self.cta_to_cod = {}
        self.nit_to_cod = {}
        self.debt_col_map = {}
        nom_patterns_dict: Dict[str, str] = {}

        for r_idx, row in enumerate(ws_dg.iter_rows(values_only=True)):
            if r_idx == 0:
                self.deuda_headers = [str(c or '') for c in row]
                self.debt_col_map = {
                    str(h or '').strip().upper(): idx
                    for idx, h in enumerate(row) if h is not None and str(h).strip()
                }
                continue

            cm = self.debt_col_map
            cod = clean_str(_cell_at(row, cm.get('CODIGO', 0)))
            if not cod:
                # En hojas históricas hay filas vacías o notas bancarias sueltas sin CODIGO
                continue

            codurban = clean_str(_cell_at(row, cm.get('CODURBAN', 1)))
            aamm = clean_str(_cell_at(row, cm.get('AAMM', 2)))
            cod_full = clean_str(_cell_at(row, cm.get('COD', 3)))
            numero = clean_str(_cell_at(row, cm.get('NUMERO', 4)))
            dia = clean_str(_cell_at(row, cm.get('DIA', 5)))
            direc = clean_str(_cell_at(row, cm.get('DIREC', 6)))
            tel = clean_str(_cell_at(row, cm.get('TEL', 7)))
            fecha_vto = clean_str(_cell_at(row, cm.get('FECHA_VTO', 8)))
            nomtel = clean_str(_cell_at(row, cm.get('NOMTEL', 9)))
            nomadmon = clean_str(_cell_at(row, cm.get('NOMADMON', 10)))
            nomurban = clean_str(_cell_at(row, cm.get('NOMURBAN', 11)))
            niturban = clean_str(_cell_at(row, cm.get('NITURBAN', 12)))
            cant = to_float(_cell_at(row, cm.get('CANT', 13)))
            valor = to_float(_cell_at(row, cm.get('VALOR', 14)))
            totfac = to_float(_cell_at(row, cm.get('TOTFAC', 15)))
            mensaje1 = clean_str(_cell_at(row, cm.get('MENSAJE1', 23)))
            diapago = _cell_at(row, cm.get('DIAPAGO', 24))
            valorpago = to_float(_cell_at(row, cm.get('VALORPAGO', 25)))
            banco = clean_str(_cell_at(row, cm.get('BANCO', 26)))
            cuenta = clean_str(_cell_at(row, cm.get('CUENTA', 27)))
            retencion = to_float(_cell_at(row, cm.get('RETENCION', 28)))
            saldo = to_float(_cell_at(row, cm.get('SALDO', 29)))

            # REGLA CONTABLE ESTRICTA: Si no hay valor pagado (> 0), bajo ninguna circunstancia debe haber fecha de pago
            clean_dp = format_date_str(diapago) if (diapago and valorpago > 0) else ""

            record = {
                'row_idx': r_idx + 1,
                'codigo': cod,
                'codurban': codurban,
                'aamm': aamm,
                'cod': cod_full,
                'numero': numero,
                'dia': dia,
                'direc': direc,
                'tel': tel,
                'fecha_vto': fecha_vto,
                'nomtel': nomtel,
                'nomadmon': nomadmon,
                'nomurban': nomurban,
                'niturban': niturban,
                'cant': cant,
                'valor': valor,
                'totfac': totfac,
                'mensaje1': mensaje1,
                'diapago': clean_dp,
                'valorpago': valorpago if clean_dp else (valorpago if valorpago > 0 else 0.0),
                'banco': banco,
                'cuenta': cuenta,
                'retencion': retencion,
                'saldo': saldo,
                'inv_ym': parse_invoice_period(aamm, dia, fecha_vto),
                'raw_row': list(row)
            }
            self.deuda_general_rows.append(record)

            # Estructurar edificio
            if cod:
                if cod not in self.buildings:
                    self.buildings[cod] = {
                        'codigo': cod,
                        'nomurban': nomurban,
                        'niturban': niturban,
                        'nomtel': nomtel,
                        'direc': direc,
                        'cuentas': set(),
                        'nits': set(),
                        'nombres': set(),
                        'invoices': []
                    }
                if nomurban:
                    self.buildings[cod]['nombres'].add(nomurban)
                    if not self.buildings[cod]['nomurban']:
                        self.buildings[cod]['nomurban'] = nomurban
                if niturban:
                    self.buildings[cod]['nits'].add(niturban)
                    if not self.buildings[cod]['niturban']:
                        self.buildings[cod]['niturban'] = niturban
                    c_nit = normalize_clean_digits(niturban)
                    if len(c_nit) >= 7:
                        self.nit_to_cod[c_nit] = cod
                        if len(c_nit) >= 9:
                            # Sin dígito de verificación
                            self.nit_to_cod[c_nit[:9]] = cod
                            self.nit_to_cod[c_nit[:-1]] = cod
                if cuenta:
                    c_cta = normalize_clean_digits(cuenta)
                    if len(c_cta) >= 6:
                        self.buildings[cod]['cuentas'].add(c_cta)
                        self.cta_to_cod[c_cta] = cod
                if direc and not self.buildings[cod]['direc']:
                    self.buildings[cod]['direc'] = direc
                if nomtel and not self.buildings[cod]['nomtel']:
                    self.buildings[cod]['nomtel'] = nomtel

                self.buildings[cod]['invoices'].append(record)

        # Generar patrones de nombre limpios para matching
        for cod, binfo in self.buildings.items():
            for nom in binfo['nombres']:
                n = re.sub(r'[^A-Z0-9 ]', ' ', nom.upper())
                n = re.sub(
                    r'\b(EDIFICIO|EDIF|CONJUNTO|CONJ|RESIDENCIAL|URBANIZACION|URB|P\.H\.|PH|C\.R\.|P|H|DE|LA|LOS|LAS|EL|DEL|Y|EN)\b',
                    ' ', n
                )
                n = ' '.join(n.split())
                if len(n) >= 5 and n not in nom_patterns_dict:
                    nom_patterns_dict[n] = cod

        self.nom_patterns = sorted(nom_patterns_dict.items(), key=lambda x: len(x[0]), reverse=True)

        # 3. Cargar BANCOLOMBIA
        if progress_callback:
            progress_callback("Cargando movimientos de BANCOLOMBIA...", 0.65)

        ws_b = wb['BANCOLOMBIA']
        self.bancolombia_rows = []

        for r_idx, row in enumerate(ws_b.iter_rows(values_only=True)):
            if r_idx == 0:
                self.banco_headers = [str(c or '') for c in row]
                continue
            fecha = _cell_at(row, 1)
            val_raw = _cell_at(row, 6)
            if not fecha and val_raw is None:
                continue

            mes_ano = _cell_at(row, 0)
            documento = clean_str(_cell_at(row, 2))
            oficina = clean_str(_cell_at(row, 3))
            descripcion = clean_str(_cell_at(row, 4))
            referencia = clean_str(_cell_at(row, 5))
            valor = to_float(val_raw)
            obs_col_h = clean_str(_cell_at(row, 7))
            pertenencia = clean_str(_cell_at(row, 8))

            b_record = {
                'row_idx': r_idx + 1,
                'mes_ano': mes_ano,
                'fecha': fecha,
                'fecha_str': format_date_str(fecha),
                'documento': documento,
                'oficina': oficina,
                'descripcion': descripcion,
                'referencia': referencia,
                'valor': valor,
                'obs_col_h': obs_col_h,
                'pertenencia': pertenencia,
                'matched_codigo': pertenencia,
                'raw_row': list(row)
            }
            self.bancolombia_rows.append(b_record)

        wb.close()
        self.is_loaded = True
        if progress_callback:
            progress_callback("Datos cargados exitosamente.", 1.0)

    def reconcile(self, progress_callback: Optional[Callable[[str, float], None]] = None) -> Dict[str, Any]:
        """
        Ejecuta la conciliación entre BANCOLOMBIA y DEUDA GENERAL:
        - Determina el edificio (CODIGO) para cada abono de BANCOLOMBIA sin tener en cuenta la Col H.
        - Asigna el código en Col I ('PERTENENCIA') de BANCOLOMBIA.
        - Asigna en DEUDA GENERAL Col Y ('DIAPAGO') la fecha y Col Z ('VALORPAGO') el valor.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        if progress_callback:
            progress_callback("Iniciando conciliación bancaria...", 0.05)

        stats = {
            'total_banco_pagos': 0,
            'banco_conciliados': 0,
            'banco_pendientes': 0,
            'total_valor_conciliado': 0.0,
            'facturas_deuda_pagadas': 0,
            'edificios_afectados': set()
        }

        # Preparar cola de facturas pendientes por edificio en DEUDA GENERAL
        # Ordenadas cronológicamente por periodo (año, mes) -> NUMERO
        invoices_by_building: Dict[str, List[Dict[str, Any]]] = {}
        for b_cod in self.buildings:
            invs = sorted(self.buildings[b_cod]['invoices'], key=lambda x: (x.get('inv_ym', (2099, 12)), str(x['numero'])))
            invoices_by_building[b_cod] = invs

        total_b_rows = len(self.bancolombia_rows)

        # Paso 1: Identificar edificio para cada movimiento positivo de Bancolombia
        for idx, b_item in enumerate(self.bancolombia_rows):
            if idx % 1000 == 0 and progress_callback:
                pct = 0.05 + 0.45 * (idx / total_b_rows)
                progress_callback(f"Conciliando movimientos bancarios ({idx}/{total_b_rows})...", pct)

            val = b_item['valor']
            if val <= 0:
                continue

            stats['total_banco_pagos'] += 1
            f_str = b_item['fecha_str']
            doc = b_item['documento']
            desc = b_item['descripcion'].upper()
            ref = b_item['referencia']

            clean_digits = normalize_clean_digits(f"{ref} {doc} {desc}")
            norm_text = ' ' + ' '.join(re.sub(r'[^A-Z0-9]', ' ', f"{desc} {ref} {doc}").split()) + ' '

            matched_cod = None

            # Estrategia 1: Cuenta Bancaria (máxima certeza)
            for cta, cod in self.cta_to_cod.items():
                if cta in clean_digits:
                    matched_cod = cod
                    break

            # Estrategia 2: NIT del Edificio
            if not matched_cod:
                for nit, cod in self.nit_to_cod.items():
                    if nit in clean_digits:
                        matched_cod = cod
                        break

            # Estrategia 3: Nombre de la copropiedad
            if not matched_cod:
                for npattern, cod in self.nom_patterns:
                    if f" {npattern} " in norm_text or norm_text.startswith(f" {npattern}") or npattern in desc:
                        matched_cod = cod
                        break

            # Estrategia 4: Cruce con historial comprobado (fecha, valor)
            if not matched_cod:
                key = (f_str, round(val))
                if key in self.historical_matches:
                    candidate_cods = self.historical_matches[key]
                    if len(candidate_cods) == 1:
                        matched_cod = candidate_cods[0]

            # Estrategia 5: Código en Col H / Observación (si coincide con un edificio conocido)
            if not matched_cod and b_item.get('obs_col_h'):
                col_h_raw = str(b_item['obs_col_h']).strip().upper()
                if col_h_raw in self.buildings:
                    matched_cod = col_h_raw
                else:
                    first_tok = col_h_raw.split()[0] if col_h_raw else ""
                    if first_tok in self.buildings:
                        matched_cod = first_tok

            if matched_cod:
                b_item['pertenencia'] = matched_cod
                b_item['matched_codigo'] = matched_cod
                stats['banco_conciliados'] += 1
                stats['total_valor_conciliado'] += val
                stats['edificios_afectados'].add(matched_cod)
            else:
                stats['banco_pendientes'] += 1

        # Paso 2: Imputar pagos a DEUDA GENERAL
        # REGLA ESTRICTA DE CAUSALIDAD TEMPORAL Y REPARTO MULTIMES:
        # 1. Los pagos de años anteriores NO cancelan facturas de 2026 ni de fechas posteriores al pago.
        #    Solo cancelan facturas anteriores o correspondientes a la fecha en que se realiza el pago.
        # 2. Si el valor es mayor a una factura porque el cliente paga varios meses acumulados,
        #    el pago se reparte en estricto orden cronológico (FIFO: de la deuda más antigua a la más reciente hasta la fecha del pago).
        if progress_callback:
            progress_callback("Imputando pagos cronológicamente a facturas anteriores o del periodo...", 0.60)

        # Resetear abonos en memoria para una conciliación limpia y consistente
        for inv in self.deuda_general_rows:
            inv['valorpago'] = 0.0
            inv['diapago'] = ""
            inv['saldo'] = inv['totfac']

        # Agrupar pagos por edificio ordenados cronológicamente por fecha de pago
        payments_by_building: Dict[str, List[Dict[str, Any]]] = {}
        for b_item in self.bancolombia_rows:
            cod = b_item['pertenencia']
            if cod and b_item['valor'] > 0:
                if cod not in payments_by_building:
                    payments_by_building[cod] = []
                payments_by_building[cod].append(b_item)

        for cod, payments in payments_by_building.items():
            payments.sort(key=lambda x: str(x['fecha_str']))
            invs = invoices_by_building.get(cod, [])
            if not invs:
                continue

            # Ordenar facturas por periodo contable cronológico (año, mes) y número
            invs.sort(key=lambda x: (x.get('inv_ym', (2099, 12)), str(x['numero'])))

            for p in payments:
                p_val = p['valor']
                p_date = p['fecha_str']
                try:
                    p_ym = (int(p_date[:4]), int(p_date[5:7]))
                except (ValueError, TypeError, IndexError):
                    p_ym = (2099, 12)

                rem_p = p_val

                # Repartir el pago en las facturas de ese edificio emitidas en o antes de la fecha de pago
                for inv in invs:
                    if rem_p <= 0:
                        break

                    inv_ym = inv.get('inv_ym', (2099, 12))
                    # La factura no puede ser de un periodo posterior a la fecha del pago
                    if inv_ym > p_ym:
                        break  # Al estar ordenadas cronológicamente, ninguna factura posterior es elegible

                    pending_amount = inv['totfac'] - inv['valorpago']
                    if pending_amount > 0:
                        apply_val = min(rem_p, pending_amount)
                        inv['valorpago'] += apply_val
                        inv['diapago'] = p_date
                        inv['saldo'] = inv['totfac'] - inv['valorpago']
                        rem_p -= apply_val
                        stats['facturas_deuda_pagadas'] += 1

        # Actualizar saldos finales y garantizar que facturas sin abono NUNCA tengan fecha de pago
        for inv in self.deuda_general_rows:
            if inv['valorpago'] <= 0:
                inv['valorpago'] = 0.0
                inv['diapago'] = ""
            inv['saldo'] = inv['totfac'] - inv['valorpago']

        stats['edificios_afectados'] = len(stats['edificios_afectados'])
        if progress_callback:
            progress_callback("Conciliación completada con éxito.", 1.0)

        return stats

    def get_building_history(self, search_query: str) -> Optional[Dict[str, Any]]:
        """
        Retorna el historial completo de un edificio de lo más viejo al más reciente (AAMM ascendente).
        Búsqueda por código alfanumérico, NIT o nombre.
        """
        if not self.is_loaded:
            self.load_data()

        q = search_query.strip().upper()
        if not q:
            return None

        target_cod = None
        # 1. Buscar por código alfanumérico exacto (insensible a mayúsculas/minúsculas)
        for cod in self.buildings:
            if cod.upper() == q:
                target_cod = cod
                break

        # 2. Si la consulta es solo numérica, buscar por dígitos o NIT
        clean_q_digits = normalize_clean_digits(q)
        if not target_cod and q.isdigit() and clean_q_digits in self.buildings:
            target_cod = clean_q_digits

        if not target_cod and clean_q_digits:
            target_cod = self.nit_to_cod.get(clean_q_digits)

        # 3. Buscar por nombre o NIT parcial en lista
        if not target_cod:
            for cod, binfo in self.buildings.items():
                if any(q in nom.upper() for nom in binfo['nombres']):
                    target_cod = cod
                    break
                if any(q in nit.upper() for nit in binfo['nits']):
                    target_cod = cod
                    break

        if not target_cod or target_cod not in self.buildings:
            return None

        binfo = self.buildings[target_cod]
        invoices = sorted(binfo['invoices'], key=lambda x: (x.get('inv_ym', (2099, 12)), str(x['numero'])))

        total_totfac = sum(inv['totfac'] for inv in invoices)
        total_pagado = sum(inv['valorpago'] for inv in invoices)
        total_saldo = total_totfac - total_pagado

        return {
            'codigo': target_cod,
            'nomurban': binfo['nomurban'],
            'niturban': binfo['niturban'],
            'nomtel': binfo['nomtel'],
            'direc': binfo['direc'],
            'total_facturas': len(invoices),
            'total_facturado': total_totfac,
            'total_pagado': total_pagado,
            'total_saldo': total_saldo,
            'invoices': invoices
        }

    def get_all_buildings_summary_ascending(
        self,
        rows: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        Genera el resumen de edificios agrupados por CODIGO y NITURBAN
        ordenados ascendentemente por saldo.
        """
        if not self.is_loaded:
            self.load_data()

        source_rows = self.deuda_general_rows if rows is None else rows
        groups: Dict[Tuple[str, str], Dict[str, Any]] = {}

        for inv in source_rows:
            cod = inv['codigo']
            nit = inv['niturban']
            nom = inv['nomurban']
            key = (cod, nit)

            if key not in groups:
                groups[key] = {
                    'codigo': cod,
                    'niturban': nit,
                    'nomurban': nom,
                    'valor': 0.0,
                    'totfac': 0.0,
                    'valorpago': 0.0,
                    'saldo': 0.0
                }
            groups[key]['valor'] += inv['valor']
            groups[key]['totfac'] += inv['totfac']
            groups[key]['valorpago'] += inv['valorpago']
            groups[key]['saldo'] += (inv['totfac'] - inv['valorpago'])

        resumen = list(groups.values())
        resumen.sort(key=lambda x: (x['saldo'], str(x['codigo']), str(x['niturban'])))
        return resumen

    def save_reconciled_workbook(self, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None):
        """
        Guarda el archivo Excel original actualizando:
        - BANCOLOMBIA: Columna I ('PERTENENCIA') con el código del edificio.
        - Hoja de deuda ('DEUDA GENERAL' o 'DEUDA 2017-2026'): DIAPAGO, VALORPAGO y SALDO con fórmula.
        """
        if os.path.exists(output_path):
            try:
                with open(output_path, 'r+b'):
                    pass
            except PermissionError:
                raise PermissionError(
                    f"El archivo '{os.path.basename(output_path)}' está abierto en Microsoft Excel.\n"
                    "Por favor cierre el archivo en Excel antes de guardar."
                )

        if progress_callback:
            progress_callback("Abriendo archivo para escritura...", 0.1)

        wb = openpyxl.load_workbook(self.file_path)

        # 1. Actualizar BANCOLOMBIA
        if 'BANCOLOMBIA' in wb.sheetnames:
            if progress_callback:
                progress_callback("Actualizando columna PERTENENCIA en BANCOLOMBIA...", 0.3)
            ws_b = wb['BANCOLOMBIA']
            ws_b.cell(row=1, column=9, value="PERTENENCIA")
            ws_b.cell(row=1, column=9).font = Font(bold=True)

            for b_item in self.bancolombia_rows:
                r_idx = b_item['row_idx']
                pert_val = b_item['pertenencia']
                if pert_val:
                    ws_b.cell(row=r_idx, column=9, value=pert_val)

        # 2. Actualizar hoja de deuda ('DEUDA GENERAL' o 'DEUDA 2017-2026')
        target_sheet = self.debt_sheet_name if self.debt_sheet_name in wb.sheetnames else (
            'DEUDA GENERAL' if 'DEUDA GENERAL' in wb.sheetnames else (
                'DEUDA 2017-2026' if 'DEUDA 2017-2026' in wb.sheetnames else None
            )
        )
        if target_sheet:
            if progress_callback:
                progress_callback(f"Actualizando DIAPAGO, VALORPAGO y SALDO en {target_sheet}...", 0.6)
            ws_dg = wb[target_sheet]
            cm = self.debt_col_map
            col_totfac = cm.get('TOTFAC', 15) + 1
            col_dp = cm.get('DIAPAGO', 24 if target_sheet == 'DEUDA GENERAL' else 19) + 1
            col_vp = cm.get('VALORPAGO', 25 if target_sheet == 'DEUDA GENERAL' else 20) + 1
            col_sd = cm.get('SALDO', 29 if target_sheet == 'DEUDA GENERAL' else 26) + 1

            let_tf = get_column_letter(col_totfac)
            let_vp = get_column_letter(col_vp)

            ws_dg.cell(row=1, column=col_dp, value="DIAPAGO")
            ws_dg.cell(row=1, column=col_vp, value="VALORPAGO")
            ws_dg.cell(row=1, column=col_sd, value="SALDO")

            for inv in self.deuda_general_rows:
                r_idx = inv['row_idx']
                dp = inv['diapago']
                vp = inv['valorpago']

                c_dp = ws_dg.cell(row=r_idx, column=col_dp)
                c_vp = ws_dg.cell(row=r_idx, column=col_vp)
                c_sd = ws_dg.cell(row=r_idx, column=col_sd)

                if vp > 0 and dp:
                    c_dp.value = dp
                    c_vp.value = vp
                else:
                    c_dp.value = None
                    c_vp.value = 0
                c_sd.value = f"={let_tf}{r_idx}-{let_vp}{r_idx}"

        if progress_callback:
            progress_callback(f"Guardando archivo en {os.path.basename(output_path)}...", 0.85)

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback("Archivo guardado exitosamente.", 1.0)

    @staticmethod
    def _safe_sheet_title(title: str) -> str:
        """Limpia caracteres inválidos y recorta el nombre de hoja a máximo 31 caracteres."""
        cleaned = re.sub(r'[\\/*?:\[\]]', '_', str(title or 'Hoja')).strip()
        return (cleaned[:31] or 'Hoja')

    @staticmethod
    def _check_output_writable(output_path: str):
        if os.path.exists(output_path):
            try:
                with open(output_path, 'r+b'):
                    pass
            except PermissionError:
                raise PermissionError(
                    f"El archivo '{os.path.basename(output_path)}' está abierto en Microsoft Excel.\n"
                    "Por favor cierre el archivo en Excel antes de guardar."
                )

    def _build_consolidado_workbook(
        self,
        rows: List[Dict[str, Any]],
        output_path: str,
        sheet1_title: str = "Consolidado NITURBAN",
        sheet2_title: str = "Resumen por Saldo Ascendente",
        total_general_label: str = "TOTAL GENERAL",
        progress_callback: Optional[Callable[[str, float], None]] = None
    ) -> Dict[str, Any]:
        """
        Genera un libro Excel consolidado con fórmulas vivas en todas las filas de saldo,
        subtotales por NITURBAN (azul claro), TOTAL GENERAL (azul oscuro) y pestaña de
        Resumen por CODIGO y NITURBAN ordenado ascendentemente por SALDO.
        """
        self._check_output_writable(output_path)

        if progress_callback:
            progress_callback("Preparando libro consolidado...", 0.05)

        from collections import OrderedDict

        wb = openpyxl.Workbook()
        ws_det = wb.active
        s1_name = self._safe_sheet_title(sheet1_title)
        s2_name = self._safe_sheet_title(sheet2_title)
        if s2_name == s1_name:
            s2_name = self._safe_sheet_title(f"{sheet2_title[:25]}_Res")
        ws_det.title = s1_name

        # Estilos oficiales
        fill_header = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")

        fill_subtotal = PatternFill(start_color="BDD7EE", end_color="BDD7EE", fill_type="solid")
        font_subtotal = Font(name="Calibri", size=10, bold=True, color="000000")

        fill_total_gral = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        font_total_gral = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

        border_thin = Border(
            left=Side(style="thin", color="D9D9D9"),
            right=Side(style="thin", color="D9D9D9"),
            top=Side(style="thin", color="D9D9D9"),
            bottom=Side(style="thin", color="D9D9D9")
        )

        align_left = Alignment(horizontal="left", vertical="center")
        align_right = Alignment(horizontal="right", vertical="center")
        align_center = Alignment(horizontal="center", vertical="center")
        num_format = "#,##0"

        # Encabezados de la Hoja 1 (13 columnas solicitadas)
        headers = [
            "CODIGO", "NOMURBAN", "NUMERO", "NITURBAN", "MENSAJE1",
            "NOMTEL", "DIREC", "CANT", "VALOR", "TOTFAC",
            "DIAPAGO", "VALORPAGO", "SALDO"
        ]
        ws_det.append(headers)
        for col_idx in range(1, 14):
            c = ws_det.cell(row=1, column=col_idx)
            c.fill = fill_header
            c.font = font_header
            c.alignment = align_center

        ws_det.freeze_panes = "A2"

        if progress_callback:
            progress_callback("Ordenando registros por CODIGO -> NITURBAN -> AAMM...", 0.15)

        sorted_rows = sorted(
            rows,
            key=lambda x: (
                str(x['codigo'] or ''),
                str(x['niturban'] or ''),
                x.get('inv_ym', (2099, 12)),
                str(x['numero'] or '')
            )
        )

        groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = OrderedDict()
        for r in sorted_rows:
            key = (str(r['codigo'] or ''), str(r['niturban'] or ''))
            if key not in groups:
                groups[key] = []
            groups[key].append(r)

        current_excel_row = 2
        subtotal_rows: List[int] = []
        group_summaries: List[Dict[str, Any]] = []
        total_groups = len(groups)

        for g_idx, ((cod, nit), g_rows) in enumerate(groups.items()):
            if g_idx % 50 == 0 and progress_callback:
                pct = 0.15 + 0.65 * (g_idx / max(1, total_groups))
                progress_callback(f"Generando consolidado: grupo {g_idx+1} de {total_groups}...", pct)

            group_start_row = current_excel_row
            nomurban_repr = ""
            for gr in g_rows:
                if gr.get('nomurban'):
                    nomurban_repr = gr['nomurban']
                    break

            sum_totfac = 0.0
            sum_valorpago = 0.0

            for item in g_rows:
                cant_val = round(item['cant']) if item['cant'] else 0
                valor_val = round(item['valor']) if item['valor'] else 0
                totfac_val = round(item['totfac']) if item['totfac'] else 0
                valorpago_val = round(item['valorpago']) if item['valorpago'] else 0
                diapago_str = item['diapago'] if (valorpago_val > 0 and item.get('diapago')) else ""

                sum_totfac += totfac_val
                sum_valorpago += valorpago_val

                saldo_formula = f"=J{current_excel_row}-L{current_excel_row}"

                row_vals = [
                    str(item['codigo'] or ''),
                    item['nomurban'],
                    str(item['numero'] or ''),
                    str(item['niturban'] or ''),
                    item['mensaje1'],
                    item['nomtel'],
                    item['direc'],
                    cant_val,
                    valor_val,
                    totfac_val,
                    diapago_str,
                    valorpago_val,
                    saldo_formula
                ]
                ws_det.append(row_vals)

                for c_i in range(1, 14):
                    cell = ws_det.cell(row=current_excel_row, column=c_i)
                    cell.border = border_thin
                    if c_i in (8, 9, 10, 12, 13):
                        cell.number_format = num_format
                        cell.alignment = align_right
                    elif c_i in (1, 3, 4, 11):
                        if c_i in (1, 3, 4):
                            cell.number_format = "@"
                        cell.alignment = align_center
                    else:
                        cell.alignment = align_left

                current_excel_row += 1

            group_end_row = current_excel_row - 1

            nit_label = nit if nit else "SIN NIT"
            subtotal_label = f"TOTAL  {cod} — NIT {nit_label}"

            f_valor = f"=SUM(I{group_start_row}:I{group_end_row})"
            f_totfac = f"=SUM(J{group_start_row}:J{group_end_row})"
            f_valorpago = f"=SUM(L{group_start_row}:L{group_end_row})"
            f_saldo = f"=SUM(M{group_start_row}:M{group_end_row})"

            subtotal_vals = [
                subtotal_label,
                nomurban_repr,
                None,
                nit,
                None,
                None,
                None,
                None,
                f_valor,
                f_totfac,
                None,
                f_valorpago,
                f_saldo
            ]
            ws_det.append(subtotal_vals)
            subtotal_rows.append(current_excel_row)
            group_summaries.append({
                'codigo': cod,
                'niturban': nit,
                'nomurban': nomurban_repr,
                'subtotal_row': current_excel_row,
                'saldo_calc': sum_totfac - sum_valorpago
            })

            for c_i in range(1, 14):
                cell = ws_det.cell(row=current_excel_row, column=c_i)
                cell.fill = fill_subtotal
                cell.font = font_subtotal
                cell.border = border_thin
                if c_i in (9, 10, 12, 13):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_i == 4:
                    cell.number_format = "@"
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

            current_excel_row += 1

        # TOTAL GENERAL al cierre del archivo (en azul oscuro)
        total_gen_row = current_excel_row
        if subtotal_rows:
            if len(subtotal_rows) <= 250:
                f_gen_valor = "=" + "+".join(f"I{r}" for r in subtotal_rows)
                f_gen_totfac = "=" + "+".join(f"J{r}" for r in subtotal_rows)
                f_gen_valorpago = "=" + "+".join(f"L{r}" for r in subtotal_rows)
                f_gen_saldo = "=" + "+".join(f"M{r}" for r in subtotal_rows)
            else:
                f_gen_valor = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", I2:I{total_gen_row-1})'
                f_gen_totfac = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", J2:J{total_gen_row-1})'
                f_gen_valorpago = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", L2:L{total_gen_row-1})'
                f_gen_saldo = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", M2:M{total_gen_row-1})'
        else:
            f_gen_valor = f_gen_totfac = f_gen_valorpago = f_gen_saldo = 0

        ws_det.append([
            total_general_label, None, None, None, None,
            None, None, None, f_gen_valor, f_gen_totfac,
            None, f_gen_valorpago, f_gen_saldo
        ])

        for c_i in range(1, 14):
            cell = ws_det.cell(row=total_gen_row, column=c_i)
            cell.fill = fill_total_gral
            cell.font = font_total_gral
            cell.border = border_thin
            if c_i in (9, 10, 12, 13):
                cell.number_format = num_format
                cell.alignment = align_right
            else:
                cell.alignment = align_left

        col_widths = {
            1: 22, 2: 36, 3: 12, 4: 16, 5: 34,
            6: 30, 7: 30, 8: 10, 9: 14, 10: 16,
            11: 14, 12: 16, 13: 16
        }
        for c_i, w in col_widths.items():
            ws_det.column_dimensions[get_column_letter(c_i)].width = w

        # ==============================================================================
        # Hoja 2: Resumen por CODIGO y NITURBAN ordenado ascendentemente por SALDO
        #         con todas sus celdas numéricas en fórmulas vivas enlazadas a Hoja 1
        # ==============================================================================
        if progress_callback:
            progress_callback(f"Generando pestaña '{s2_name}'...", 0.85)

        ws_res = wb.create_sheet(title=s2_name)
        res_headers = ["CODIGO", "NITURBAN", "NOMURBAN", "VALOR", "TOTFAC", "VALORPAGO", "SALDO"]
        ws_res.append(res_headers)

        for col_idx in range(1, 8):
            c = ws_res.cell(row=1, column=col_idx)
            c.fill = fill_header
            c.font = font_header
            c.alignment = align_center

        ws_res.freeze_panes = "A2"

        group_summaries.sort(key=lambda x: (x['saldo_calc'], x['codigo'], x['niturban']))
        s1_ref = s1_name.replace("'", "''")

        r_start = 2
        for item in group_summaries:
            c_row = ws_res.max_row + 1
            sub_r = item['subtotal_row']
            f_val_res = f"='{s1_ref}'!I{sub_r}"
            f_tf_res = f"='{s1_ref}'!J{sub_r}"
            f_vp_res = f"='{s1_ref}'!L{sub_r}"
            f_saldo_res = f"=E{c_row}-F{c_row}"

            ws_res.append([
                item['codigo'],
                item['niturban'] if item['niturban'] else "",
                item['nomurban'],
                f_val_res,
                f_tf_res,
                f_vp_res,
                f_saldo_res
            ])

            for c_i in range(1, 8):
                cell = ws_res.cell(row=c_row, column=c_i)
                cell.border = border_thin
                if c_i in (4, 5, 6, 7):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_i in (1, 2):
                    cell.number_format = "@"
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

        r_last = ws_res.max_row
        r_tot_res = r_last + 1

        if r_last >= r_start:
            res_tot_vals = [
                "TOTAL GENERAL", None, None,
                f"=SUM(D{r_start}:D{r_last})",
                f"=SUM(E{r_start}:E{r_last})",
                f"=SUM(F{r_start}:F{r_last})",
                f"=SUM(G{r_start}:G{r_last})"
            ]
        else:
            res_tot_vals = ["TOTAL GENERAL", None, None, 0, 0, 0, 0]

        ws_res.append(res_tot_vals)

        for c_i in range(1, 8):
            cell = ws_res.cell(row=r_tot_res, column=c_i)
            cell.fill = fill_total_gral
            cell.font = font_total_gral
            cell.border = border_thin
            if c_i in (4, 5, 6, 7):
                cell.number_format = num_format
                cell.alignment = align_right
            else:
                cell.alignment = align_left

        res_col_widths = {1: 14, 2: 18, 3: 40, 4: 16, 5: 18, 6: 18, 7: 18}
        for c_i, w in res_col_widths.items():
            ws_res.column_dimensions[get_column_letter(c_i)].width = w

        if progress_callback:
            progress_callback(f"Guardando libro en {os.path.basename(output_path)}...", 0.95)

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback("Libro Excel generado exitosamente.", 1.0)

        return {
            'total_grupos': len(group_summaries),
            'total_registros': len(sorted_rows),
            'output_path': output_path
        }

    def generate_consolidado_excel(self, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None):
        """
        Genera el archivo Excel de Consolidado Detallado completo con las dos pestañas requeridas:
        1. 'Consolidado NITURBAN'
        2. 'Resumen por Saldo Ascendente'
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        return self._build_consolidado_workbook(
            rows=self.deuda_general_rows,
            output_path=output_path,
            sheet1_title="Consolidado NITURBAN",
            sheet2_title="Resumen por Saldo Ascendente",
            total_general_label="TOTAL GENERAL",
            progress_callback=progress_callback
        )

    def export_buildings_by_prefix_excel(self, prefix: str, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None) -> Dict[str, Any]:
        """
        Exporta un libro Excel con los registros cuyo CODIGO alfanumérico comienza por
        los 2 primeros dígitos/caracteres indicados, manteniendo exactamente la estructura
        consolidada por CODIGO -> NITURBAN -> AAMM, subtotales en azul claro, TOTAL GENERAL
        en azul oscuro, fórmulas vivas y hoja de Resumen por Saldo Ascendente.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        pref = str(prefix).strip().upper()
        if len(pref) < 2:
            raise ValueError("Debe ingresar los 2 primeros dígitos o caracteres del código de edificio.")

        matching_rows = []
        matched_cods = set()
        for inv in self.deuda_general_rows:
            c_upper = str(inv.get('codigo') or '').strip().upper()
            c_urban = str(inv.get('codurban') or '').strip().upper()
            if c_upper.startswith(pref) or c_urban == pref:
                matching_rows.append(inv)
                matched_cods.add(inv['codigo'])

        if not matching_rows:
            raise ValueError(f"No se encontró ningún edificio con los 2 primeros dígitos '{pref}'.")

        self._build_consolidado_workbook(
            rows=matching_rows,
            output_path=output_path,
            sheet1_title=f"Consolidado {pref}",
            sheet2_title=f"Resumen Saldo {pref}",
            total_general_label=f"TOTAL GENERAL PREFIJO [{pref}]",
            progress_callback=progress_callback
        )

        return {
            'prefix': pref,
            'total_edificios': len(matched_cods),
            'total_registros': len(matching_rows),
            'edificios': sorted(matched_cods),
            'output_path': output_path
        }

    def export_single_building_excel(self, building_code: str, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None) -> Dict[str, Any]:
        """
        Exporta un libro Excel para un único edificio (código alfanumérico de 4 dígitos),
        con la misma estructura consolidada por CODIGO -> NITURBAN -> AAMM, subtotales por
        NITURBAN en azul claro, TOTAL GENERAL en azul oscuro, fórmulas vivas y Resumen por Saldo.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        code = str(building_code).strip().upper()
        hist = self.get_building_history(code)
        if not hist:
            raise ValueError(f"No se encontró el edificio con código '{code}'. Verifique el código alfanumérico de 4 dígitos.")

        target_cod = hist['codigo']
        matching_rows = [
            inv for inv in self.deuda_general_rows
            if str(inv.get('codigo') or '').strip().upper() == target_cod.upper()
        ]
        if not matching_rows:
            matching_rows = hist['invoices']

        self._build_consolidado_workbook(
            rows=matching_rows,
            output_path=output_path,
            sheet1_title=f"Consolidado {target_cod}",
            sheet2_title=f"Resumen Saldo {target_cod}",
            total_general_label=f"TOTAL GENERAL {target_cod}",
            progress_callback=progress_callback
        )

        return {
            'codigo': hist['codigo'],
            'nomurban': hist['nomurban'],
            'total_facturas': hist['total_facturas'],
            'total_facturado': hist['total_facturado'],
            'total_pagado': hist['total_pagado'],
            'total_saldo': hist['total_saldo'],
            'output_path': output_path
        }
