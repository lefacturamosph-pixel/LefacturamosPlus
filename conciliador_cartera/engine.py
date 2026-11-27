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
    except:
        return 0.0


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
        self.historical_matches: Dict[Tuple[str, int], List[str]] = {}
        self.is_loaded = False

    def load_data(self, progress_callback: Optional[Callable[[str, float], None]] = None):
        """Carga en memoria las hojas requeridas del archivo Excel."""
        if progress_callback:
            progress_callback("Abriendo archivo Excel...", 0.05)

        wb = openpyxl.load_workbook(self.file_path, read_only=True, data_only=True)
        sheet_names = wb.sheetnames

        if 'DEUDA GENERAL' not in sheet_names:
            raise ValueError("El archivo no contiene la pestaña requerida 'DEUDA GENERAL'.")
        if 'BANCOLOMBIA' not in sheet_names:
            raise ValueError("El archivo no contiene la pestaña requerida 'BANCOLOMBIA'.")

        has_d2 = 'DEUDA 2017-2026' in sheet_names

        # 1. Cargar DEUDA 2017-2026 si existe para enriquecer el historial de pagos
        if has_d2:
            if progress_callback:
                progress_callback("Cargando histórico verificado de pagos...", 0.15)
            ws_d2 = wb['DEUDA 2017-2026']
            for r_idx, row in enumerate(ws_d2.iter_rows(values_only=True)):
                if r_idx == 0 or not row[0]:
                    continue
                cod = str(row[0]).strip()
                dp = row[19]  # DIAPAGO
                vp = row[20]  # VALORPAGO
                if dp and vp:
                    fvp = to_float(vp)
                    if fvp > 0:
                        d_str = format_date_str(dp)
                        key = (d_str, round(fvp))
                        if key not in self.historical_matches:
                            self.historical_matches[key] = []
                        if cod not in self.historical_matches[key]:
                            self.historical_matches[key].append(cod)

        # 2. Cargar DEUDA GENERAL
        if progress_callback:
            progress_callback("Cargando facturas de DEUDA GENERAL...", 0.35)

        ws_dg = wb['DEUDA GENERAL']
        self.deuda_general_rows = []
        self.buildings = {}
        self.cta_to_cod = {}
        self.nit_to_cod = {}
        nom_patterns_dict: Dict[str, str] = {}

        for r_idx, row in enumerate(ws_dg.iter_rows(values_only=True)):
            if r_idx == 0:
                self.deuda_headers = [str(c or '') for c in row]
                continue
            if not row[0] and not row[11]:
                continue

            cod = str(row[0] or '').strip()
            codurban = str(row[1] or '').strip()
            aamm = str(row[2] or '').strip()
            cod_full = str(row[3] or '').strip()
            numero = str(row[4] or '').strip()
            dia = str(row[5] or '').strip()
            direc = str(row[6] or '').strip()
            tel = str(row[7] or '').strip()
            fecha_vto = str(row[8] or '').strip()
            nomtel = str(row[9] or '').strip()
            nomadmon = str(row[10] or '').strip()
            nomurban = str(row[11] or '').strip()
            niturban = str(row[12] or '').strip()
            cant = to_float(row[13])
            valor = to_float(row[14])
            totfac = to_float(row[15])
            mensaje1 = str(row[23] or '').strip()
            diapago = row[24]
            valorpago = to_float(row[25])
            banco = str(row[26] or '').strip()
            cuenta = str(row[27] or '').strip()
            retencion = to_float(row[28])
            saldo = to_float(row[29])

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
            if not row[1] and row[6] is None:
                continue

            mes_ano = row[0]
            fecha = row[1]
            documento = str(row[2] or '').strip()
            oficina = str(row[3] or '').strip()
            descripcion = str(row[4] or '').strip()
            referencia = str(row[5] or '').strip()
            valor = to_float(row[6])
            obs_col_h = str(row[7] or '').strip()  # Col H: IGNORAR según instrucción
            pertenencia = str(row[8] or '').strip() if len(row) > 8 and row[8] is not None else ""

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
                except:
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
        Búsqueda por código, NIT o nombre.
        """
        if not self.is_loaded:
            self.load_data()

        q = search_query.strip().upper()
        if not q:
            return None

        clean_q_digits = normalize_clean_digits(q)

        target_cod = None
        # Buscar por código exacto
        if q in self.buildings:
            target_cod = q
        elif clean_q_digits and clean_q_digits in self.buildings:
            target_cod = clean_q_digits

        # Buscar por NIT
        if not target_cod and clean_q_digits:
            target_cod = self.nit_to_cod.get(clean_q_digits)

        # Buscar por nombre o código en lista
        if not target_cod:
            for cod, binfo in self.buildings.items():
                if q == cod.upper():
                    target_cod = cod
                    break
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

    def get_all_buildings_summary_ascending(self) -> List[Dict[str, Any]]:
        """
        Genera el resumen de todos los edificios agrupados por CODIGO y NITURBAN
        ordenados ascendentemente por saldo (tal como Resumen_CODIGO_NITURBAN_por_Saldo Ascendente).
        """
        if not self.is_loaded:
            self.load_data()

        groups: Dict[Tuple[str, str], Dict[str, Any]] = {}

        for inv in self.deuda_general_rows:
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
        # Orden ascendente por saldo
        resumen.sort(key=lambda x: x['saldo'])
        return resumen

    def save_reconciled_workbook(self, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None):
        """
        Guarda el archivo Excel original actualizando:
        - BANCOLOMBIA: Columna I ('PERTENENCIA') con el código del edificio.
        - DEUDA GENERAL: Columna Y ('DIAPAGO') fecha, Columna Z ('VALORPAGO') valor, Columna AD ('SALDO') fórmula.
        """
        # Verificar si el archivo destino existe y si está bloqueado por Excel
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

        # 2. Actualizar DEUDA GENERAL
        if 'DEUDA GENERAL' in wb.sheetnames:
            if progress_callback:
                progress_callback("Actualizando DIAPAGO, VALORPAGO y SALDO en DEUDA GENERAL...", 0.6)
            ws_dg = wb['DEUDA GENERAL']
            ws_dg.cell(row=1, column=25, value="DIAPAGO")
            ws_dg.cell(row=1, column=26, value="VALORPAGO")
            ws_dg.cell(row=1, column=30, value="SALDO")

            for inv in self.deuda_general_rows:
                r_idx = inv['row_idx']
                dp = inv['diapago']
                vp = inv['valorpago']

                c_dp = ws_dg.cell(row=r_idx, column=25)
                c_vp = ws_dg.cell(row=r_idx, column=26)
                c_sd = ws_dg.cell(row=r_idx, column=30)

                # REGLA CONTABLE ESTRICTA: Si no hay valor pagado (> 0), la celda de fecha se limpia (None).
                # Jamás debe quedar una fecha sin su correspondiente valor pagado.
                # NOTA: En openpyxl ws.cell(..., value=None) no modifica el valor. Se debe asignar cell.value = None explícitamente.
                if vp > 0 and dp:
                    c_dp.value = dp
                    c_vp.value = vp
                else:
                    c_dp.value = None
                    c_vp.value = 0
                # Fórmula para saldo: =P{row}-Z{row}
                c_sd.value = f"=P{r_idx}-Z{r_idx}"

        if progress_callback:
            progress_callback(f"Guardando archivo en {os.path.basename(output_path)}...", 0.85)

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback("Archivo guardado exitosamente.", 1.0)

    def generate_consolidado_excel(self, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None):
        """
        Genera el archivo Excel de Consolidado Detallado con las dos pestañas requeridas:
        1. 'Consolidado NITURBAN':
           - Detalle ordenado por CODIGO -> NITURBAN -> AAMM (cronológico).
           - Columnas: CODIGO, NOMURBAN, NUMERO, NITURBAN, MENSAJE1, NOMTEL, DIREC, CANT, VALOR, TOTFAC, DIAPAGO, VALORPAGO, SALDO.
           - SALDO en detalle con fórmula =J{row}-L{row}.
           - Subtotal por NITURBAN en azul claro (#BDD7EE) con fórmulas SUM(I..), SUM(J..), SUM(L..), SUM(M..).
           - TOTAL GENERAL en azul oscuro (#1F4E79) con fórmulas al cierre.
           - Formato de número: #,##0 (sin decimales, separador de miles).
           - Primera fila congelada.
        2. 'Resumen por Saldo Ascendente':
           - Resumen por CODIGO y NITURBAN ordenado en forma ascendente por SALDO.
           - Totales con fórmulas y primera fila congelada.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        if progress_callback:
            progress_callback("Preparando libro consolidado...", 0.05)

        wb = openpyxl.Workbook()
        ws_det = wb.active
        ws_det.title = "Consolidado NITURBAN"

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

        # Encabezados de la Hoja 1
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

        # Ordenar registros de detalle: CODIGO -> NITURBAN -> AAMM
        if progress_callback:
            progress_callback("Ordenando registros cronológicamente...", 0.15)

        sorted_rows = sorted(
            self.deuda_general_rows,
            key=lambda x: (
                str(x['codigo'] or ''),
                str(x['niturban'] or ''),
                x.get('inv_ym', (2099, 12)),
                str(x['numero'] or '')
            )
        )

        # Agrupar por (CODIGO, NITURBAN)
        from collections import OrderedDict
        groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = OrderedDict()
        for r in sorted_rows:
            key = (str(r['codigo'] or ''), str(r['niturban'] or ''))
            if key not in groups:
                groups[key] = []
            groups[key].append(r)

        current_excel_row = 2
        subtotal_rows: List[int] = []
        total_groups = len(groups)

        for g_idx, ((cod, nit), g_rows) in enumerate(groups.items()):
            if g_idx % 50 == 0 and progress_callback:
                pct = 0.15 + 0.65 * (g_idx / max(1, total_groups))
                progress_callback(f"Generando consolidado: grupo {g_idx+1} de {total_groups}...", pct)

            group_start_row = current_excel_row
            nomurban_repr = g_rows[0]['nomurban']

            for item in g_rows:
                cant_val = round(item['cant']) if item['cant'] else 0
                valor_val = round(item['valor']) if item['valor'] else 0
                totfac_val = round(item['totfac']) if item['totfac'] else 0
                valorpago_val = round(item['valorpago']) if item['valorpago'] else 0
                # REGLA: Si no hay valor pagado (> 0), no hay fecha
                diapago_str = item['diapago'] if (valorpago_val > 0 and item.get('diapago')) else ""

                saldo_formula = f"=J{current_excel_row}-L{current_excel_row}"

                row_vals = [
                    item['codigo'],
                    item['nomurban'],
                    item['numero'],
                    item['niturban'] if item['niturban'] else "",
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

                # Formato celdas de detalle
                for c_i in range(1, 14):
                    cell = ws_det.cell(row=current_excel_row, column=c_i)
                    cell.border = border_thin
                    if c_i in (8, 9, 10, 12, 13):
                        cell.number_format = num_format
                        cell.alignment = align_right
                    elif c_i in (1, 3, 4, 11):
                        cell.alignment = align_center
                    else:
                        cell.alignment = align_left

                current_excel_row += 1

            group_end_row = current_excel_row - 1

            # Fila de Subtotal por NITURBAN (en azul claro)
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

            # Estilizar fila de subtotal
            for c_i in range(1, 14):
                cell = ws_det.cell(row=current_excel_row, column=c_i)
                cell.fill = fill_subtotal
                cell.font = font_subtotal
                cell.border = border_thin
                if c_i in (9, 10, 12, 13):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_i == 4:
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

            current_excel_row += 1

        # TOTAL GENERAL al cierre del archivo (en azul oscuro)
        total_gen_row = current_excel_row
        if subtotal_rows:
            # Sumar las filas de subtotal con fórmula compacta
            # Si hay muchos subtotales, usar SUMIF o lista de celdas por bloques
            if len(subtotal_rows) <= 250:
                f_gen_valor = "=" + "+".join(f"I{r}" for r in subtotal_rows)
                f_gen_totfac = "=" + "+".join(f"J{r}" for r in subtotal_rows)
                f_gen_valorpago = "=" + "+".join(f"L{r}" for r in subtotal_rows)
                f_gen_saldo = "=" + "+".join(f"M{r}" for r in subtotal_rows)
            else:
                # Usar SUMIF sobre la columna A que contiene "TOTAL"
                f_gen_valor = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", I2:I{total_gen_row-1})'
                f_gen_totfac = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", J2:J{total_gen_row-1})'
                f_gen_valorpago = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", L2:L{total_gen_row-1})'
                f_gen_saldo = f'=SUMIF(A2:A{total_gen_row-1}, "TOTAL*", M2:M{total_gen_row-1})'
        else:
            f_gen_valor = 0
            f_gen_totfac = 0
            f_gen_valorpago = 0
            f_gen_saldo = 0

        tot_gen_vals = [
            "TOTAL GENERAL", None, None, None, None,
            None, None, None, f_gen_valor, f_gen_totfac,
            None, f_gen_valorpago, f_gen_saldo
        ]
        ws_det.append(tot_gen_vals)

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

        # Ajuste de anchos de columna para Hoja 1
        col_widths = {
            1: 22, 2: 36, 3: 12, 4: 16, 5: 34,
            6: 30, 7: 30, 8: 10, 9: 14, 10: 16,
            11: 14, 12: 16, 13: 16
        }
        for c_i, w in col_widths.items():
            ws_det.column_dimensions[get_column_letter(c_i)].width = w

        # ==============================================================================
        # Hoja 2: 'Resumen por Saldo Ascendente'
        # ==============================================================================
        if progress_callback:
            progress_callback("Generando pestaña 'Resumen por Saldo Ascendente'...", 0.85)

        ws_res = wb.create_sheet(title="Resumen por Saldo Ascendente")
        res_headers = ["CODIGO", "NITURBAN", "NOMURBAN", "VALOR", "TOTFAC", "VALORPAGO", "SALDO"]
        ws_res.append(res_headers)

        for col_idx in range(1, 8):
            c = ws_res.cell(row=1, column=col_idx)
            c.fill = fill_header
            c.font = font_header
            c.alignment = align_center

        ws_res.freeze_panes = "A2"

        resumen_data = self.get_all_buildings_summary_ascending()
        r_start = 2
        for r_item in resumen_data:
            c_row = ws_res.max_row + 1
            f_saldo_res = f"=E{c_row}-F{c_row}"  # TOTFAC - VALORPAGO
            row_data = [
                r_item['codigo'],
                r_item['niturban'] if r_item['niturban'] else "",
                r_item['nomurban'],
                round(r_item['valor']),
                round(r_item['totfac']),
                round(r_item['valorpago']),
                f_saldo_res
            ]
            ws_res.append(row_data)

            for c_i in range(1, 8):
                cell = ws_res.cell(row=c_row, column=c_i)
                cell.border = border_thin
                if c_i in (4, 5, 6, 7):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_i in (1, 2):
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

        r_last = ws_res.max_row
        r_tot_res = r_last + 1

        res_tot_vals = [
            "TOTAL GENERAL", None, None,
            f"=SUM(D{r_start}:D{r_last})",
            f"=SUM(E{r_start}:E{r_last})",
            f"=SUM(F{r_start}:F{r_last})",
            f"=SUM(G{r_start}:G{r_last})"
        ]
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
            progress_callback(f"Guardando libro consolidado en {os.path.basename(output_path)}...", 0.95)

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback("Libro consolidado generado exitosamente.", 1.0)

    def export_buildings_by_prefix_excel(self, prefix: str, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None) -> Dict[str, Any]:
        """
        Exporta una hoja de Excel con todos los edificios que coincidan con los dos primeros dígitos (CODURBAN).
        Incluye:
        - Pestaña 1: Detalle Facturación y Pagos ordenado por CODIGO -> AAMM cronológico con subtotales en azul claro (#BDD7EE) y total general (#1F4E79).
        - Pestaña 2: Resumen Ejecutivo por Edificio ordenado por Saldo con total general.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        pref = str(prefix).strip().upper()
        if not pref:
            raise ValueError("Debe ingresar los 2 primeros dígitos del código de edificio.")

        matching_buildings = {}
        for cod, binfo in self.buildings.items():
            c_upper = cod.upper()
            c_urban = ""
            if binfo['invoices']:
                c_urban = str(binfo['invoices'][0].get('codurban', '')).strip().upper()
            if c_upper.startswith(pref) or c_urban == pref:
                matching_buildings[cod] = binfo

        if not matching_buildings:
            raise ValueError(f"No se encontró ningún edificio con los 2 primeros dígitos '{pref}'.")

        # Verificar si el destino está bloqueado
        if os.path.exists(output_path):
            try:
                with open(output_path, 'r+b'):
                    pass
            except PermissionError:
                raise PermissionError(
                    f"El archivo '{os.path.basename(output_path)}' está abierto en Excel. Por favor ciérrelo e intente de nuevo."
                )

        if progress_callback:
            progress_callback(f"Generando reporte Excel para prefijo '{pref}'...", 0.1)

        wb = openpyxl.Workbook()
        ws_det = wb.active
        ws_det.title = f"Detalle Prefijo {pref}"

        # Estilos corporativos
        fill_dark_header = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        font_dark_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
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

        # Banner de título
        ws_det.merge_cells("A1:O1")
        banner = ws_det.cell(row=1, column=1, value=f"LEFACTURAMOS | REPORTE GRUPO DE EDIFICIOS — PREFIJO [{pref}]")
        banner.font = Font(name="Segoe UI", size=13, bold=True, color="FFFFFF")
        banner.fill = fill_dark_header
        banner.alignment = align_center
        ws_det.row_dimensions[1].height = 28

        ws_det.merge_cells("A2:O2")
        sub_banner = ws_det.cell(row=2, column=1, value=f"Total Copropiedades en el Grupo: {len(matching_buildings)}  |  Fecha de Generación: {datetime.date.today().strftime('%Y-%m-%d')}")
        sub_banner.font = Font(name="Segoe UI", size=9, italic=True, color="FFFFFF")
        sub_banner.fill = fill_dark_header
        sub_banner.alignment = align_center

        headers = [
            "CODIGO", "CODURBAN", "NOMURBAN", "NITURBAN", "N° FACTURA",
            "AAMM", "CONCEPTO", "NOMTEL", "DIREC", "CANT",
            "VALOR", "TOTFAC", "DIAPAGO", "VALORPAGO", "SALDO"
        ]
        ws_det.append(headers)
        header_row_idx = 3
        ws_det.row_dimensions[header_row_idx].height = 22
        for col_idx in range(1, 16):
            c = ws_det.cell(row=header_row_idx, column=col_idx)
            c.fill = fill_dark_header
            c.font = font_dark_header
            c.alignment = align_center

        ws_det.freeze_panes = "A4"

        curr_row = 4
        subtotal_rows = []
        sorted_cods = sorted(matching_buildings.keys())

        for b_i, cod in enumerate(sorted_cods):
            binfo = matching_buildings[cod]
            invs = sorted(binfo['invoices'], key=lambda x: (x.get('inv_ym', (2099, 12)), str(x['numero'])))
            start_b_row = curr_row

            for inv in invs:
                f_saldo = f"=L{curr_row}-N{curr_row}"  # TOTFAC - VALORPAGO
                vp_val = round(inv['valorpago']) if inv.get('valorpago') else 0
                dp_str = (inv['diapago'] or "") if vp_val > 0 else ""
                row_vals = [
                    inv['codigo'],
                    inv['codurban'],
                    inv['nomurban'],
                    inv['niturban'] or "",
                    inv['numero'],
                    inv['aamm'],
                    inv['mensaje1'],
                    inv['nomtel'],
                    inv['direc'],
                    round(inv['cant']) if inv['cant'] else 0,
                    round(inv['valor']) if inv['valor'] else 0,
                    round(inv['totfac']) if inv['totfac'] else 0,
                    dp_str,
                    vp_val,
                    f_saldo
                ]
                ws_det.append(row_vals)
                for c_idx in range(1, 16):
                    cell = ws_det.cell(row=curr_row, column=c_idx)
                    cell.border = border_thin
                    if c_idx in (10, 11, 12, 14, 15):
                        cell.number_format = num_format
                        cell.alignment = align_right
                    elif c_idx in (1, 2, 4, 5, 6, 13):
                        cell.alignment = align_center
                    else:
                        cell.alignment = align_left
                curr_row += 1

            end_b_row = curr_row - 1
            # Subtotal del edificio
            sub_label = f"TOTAL {cod} — {binfo['nomurban']}"
            sub_vals = [
                sub_label, None, None, None, None, None, None, None, None, None,
                f"=SUM(K{start_b_row}:K{end_b_row})",
                f"=SUM(L{start_b_row}:L{end_b_row})",
                None,
                f"=SUM(N{start_b_row}:N{end_b_row})",
                f"=SUM(O{start_b_row}:O{end_b_row})"
            ]
            ws_det.append(sub_vals)
            subtotal_rows.append(curr_row)

            for c_idx in range(1, 16):
                cell = ws_det.cell(row=curr_row, column=c_idx)
                cell.fill = fill_subtotal
                cell.font = font_subtotal
                cell.border = border_thin
                if c_idx in (11, 12, 14, 15):
                    cell.number_format = num_format
                    cell.alignment = align_right
                else:
                    cell.alignment = align_left
            curr_row += 1

        # TOTAL GENERAL
        tot_gen_row = curr_row
        if subtotal_rows:
            f_tot_val = "=" + "+".join(f"K{r}" for r in subtotal_rows)
            f_tot_fac = "=" + "+".join(f"L{r}" for r in subtotal_rows)
            f_tot_pag = "=" + "+".join(f"N{r}" for r in subtotal_rows)
            f_tot_sal = "=" + "+".join(f"O{r}" for r in subtotal_rows)
        else:
            f_tot_val = f_tot_fac = f_tot_pag = f_tot_sal = 0

        ws_det.append([
            f"TOTAL GENERAL PREFIJO [{pref}]", None, None, None, None, None, None, None, None, None,
            f_tot_val, f_tot_fac, None, f_tot_pag, f_tot_sal
        ])
        for c_idx in range(1, 16):
            cell = ws_det.cell(row=tot_gen_row, column=c_idx)
            cell.fill = fill_total_gral
            cell.font = font_total_gral
            cell.border = border_thin
            if c_idx in (11, 12, 14, 15):
                cell.number_format = num_format
                cell.alignment = align_right
            else:
                cell.alignment = align_left

        col_w = {
            1: 12, 2: 12, 3: 36, 4: 16, 5: 12, 6: 10,
            7: 32, 8: 26, 9: 26, 10: 8, 11: 14, 12: 16,
            13: 13, 14: 16, 15: 16
        }
        for c_i, w in col_w.items():
            ws_det.column_dimensions[get_column_letter(c_i)].width = w

        # Pestaña 2: Resumen Ejecutivo
        ws_res = wb.create_sheet(title=f"Resumen Edificios {pref}")
        ws_res.merge_cells("A1:H1")
        res_banner = ws_res.cell(row=1, column=1, value=f"RESUMEN EJECUTIVO POR EDIFICIO — PREFIJO [{pref}]")
        res_banner.font = Font(name="Segoe UI", size=12, bold=True, color="FFFFFF")
        res_banner.fill = fill_dark_header
        res_banner.alignment = align_center

        r_headers = ["CODIGO", "CODURBAN", "NOMURBAN", "NITURBAN", "FACTURAS", "TOTAL FACTURADO", "TOTAL PAGADO", "SALDO PENDIENTE"]
        ws_res.append(r_headers)
        for col_idx in range(1, 9):
            c = ws_res.cell(row=2, column=col_idx)
            c.fill = fill_dark_header
            c.font = font_dark_header
            c.alignment = align_center

        ws_res.freeze_panes = "A3"

        res_data = []
        for cod in sorted_cods:
            binfo = matching_buildings[cod]
            invs = binfo['invoices']
            tf = sum(inv['totfac'] for inv in invs)
            vp = sum(inv['valorpago'] for inv in invs)
            sd = tf - vp
            res_data.append({
                'codigo': cod,
                'codurban': invs[0].get('codurban', '') if invs else '',
                'nomurban': binfo['nomurban'],
                'niturban': binfo['niturban'] or '',
                'cant_fac': len(invs),
                'totfac': tf,
                'valorpago': vp,
                'saldo': sd
            })

        # Ordenar resumen ascendente por saldo
        res_data.sort(key=lambda x: x['saldo'])

        res_start = 3
        for item in res_data:
            c_r = ws_res.max_row + 1
            f_sd = f"=F{c_r}-G{c_r}"
            ws_res.append([
                item['codigo'], item['codurban'], item['nomurban'], item['niturban'],
                item['cant_fac'], round(item['totfac']), round(item['valorpago']), f_sd
            ])
            for c_i in range(1, 9):
                cell = ws_res.cell(row=c_r, column=c_i)
                cell.border = border_thin
                if c_i in (5, 6, 7, 8):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_i in (1, 2, 4):
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

        res_last = ws_res.max_row
        res_tot_r = res_last + 1
        ws_res.append([
            "TOTAL GENERAL", None, None, None,
            f"=SUM(E{res_start}:E{res_last})",
            f"=SUM(F{res_start}:F{res_last})",
            f"=SUM(G{res_start}:G{res_last})",
            f"=SUM(H{res_start}:H{res_last})"
        ])
        for c_i in range(1, 9):
            cell = ws_res.cell(row=res_tot_r, column=c_i)
            cell.fill = fill_total_gral
            cell.font = font_total_gral
            cell.border = border_thin
            if c_i in (5, 6, 7, 8):
                cell.number_format = num_format
                cell.alignment = align_right
            else:
                cell.alignment = align_left

        res_widths = {1: 12, 2: 12, 3: 40, 4: 16, 5: 12, 6: 18, 7: 18, 8: 18}
        for c_i, w in res_widths.items():
            ws_res.column_dimensions[get_column_letter(c_i)].width = w

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback(f"Reporte del prefijo '{pref}' generado con éxito.", 1.0)

        return {
            'prefix': pref,
            'total_edificios': len(matching_buildings),
            'edificios': list(matching_buildings.keys()),
            'output_path': output_path
        }

    def export_single_building_excel(self, building_code: str, output_path: str, progress_callback: Optional[Callable[[str, float], None]] = None) -> Dict[str, Any]:
        """
        Exporta una hoja de Excel para un único edificio (código de 4 dígitos),
        con todo su historial cronológico de facturas, abonos y saldos con fórmulas vivas.
        """
        if not self.is_loaded:
            self.load_data(progress_callback)

        code = str(building_code).strip().upper()
        hist = self.get_building_history(code)
        if not hist:
            raise ValueError(f"No se encontró el edificio con código '{code}'. Verifique el código de 4 dígitos.")

        # Verificar si el archivo destino está bloqueado
        if os.path.exists(output_path):
            try:
                with open(output_path, 'r+b'):
                    pass
            except PermissionError:
                raise PermissionError(
                    f"El archivo '{os.path.basename(output_path)}' está abierto en Excel. Por favor ciérrelo e intente de nuevo."
                )

        if progress_callback:
            progress_callback(f"Generando reporte Excel para edificio '{code}'...", 0.2)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"Historial {hist['codigo']}"

        fill_dark_header = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        font_dark_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        fill_banner = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        font_banner = Font(name="Segoe UI", size=13, bold=True, color="FFFFFF")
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

        # Banner 1
        ws.merge_cells("A1:J1")
        b1 = ws.cell(row=1, column=1, value="LEFACTURAMOS | ESTADO DE CUENTA E HISTORIAL DE FACTURACIÓN")
        b1.font = font_banner
        b1.fill = fill_banner
        b1.alignment = align_center
        ws.row_dimensions[1].height = 28

        # Fila 2: Edificio
        ws.merge_cells("A2:J2")
        b2 = ws.cell(row=2, column=1, value=f"Copropiedad: {hist['codigo']} — {hist['nomurban']}")
        b2.font = Font(name="Segoe UI", size=11, bold=True, color="1F4E79")
        b2.alignment = align_left

        # Fila 3: Detalles
        ws.merge_cells("A3:J3")
        b3 = ws.cell(row=3, column=1, value=f"NIT: {hist['niturban'] or 'N/A'}  |  Tel: {hist['nomtel'] or 'N/A'}  |  Dirección: {hist['direc'] or 'N/A'}  |  Total Facturas: {hist['total_facturas']}")
        b3.font = Font(name="Segoe UI", size=9, italic=True, color="555555")
        b3.alignment = align_left

        # Fila 4: En blanco
        ws.append([])
        ws.row_dimensions[4].height = 8

        # Fila 5: Encabezados de tabla
        headers = [
            "AAMM", "N° FACTURA", "CONCEPTO / OBSERVACIÓN", "CANT",
            "VALOR UNITARIO", "TOTAL FACTURA", "FECHA PAGO", "VALOR PAGADO", "SALDO", "ESTADO"
        ]
        ws.append(headers)
        ws.row_dimensions[5].height = 22
        for col_idx in range(1, 11):
            c = ws.cell(row=5, column=col_idx)
            c.fill = fill_dark_header
            c.font = font_dark_header
            c.alignment = align_center

        ws.freeze_panes = "A6"

        start_row = 6
        curr_row = start_row

        for inv in hist['invoices']:
            tf = inv['totfac']
            vp = inv['valorpago']
            sd = tf - vp
            if sd <= 0:
                est = "PAGADA"
            elif vp > 0:
                est = "PARCIAL"
            else:
                est = "PENDIENTE"

            f_saldo = f"=F{curr_row}-H{curr_row}"
            vp_val = round(vp) if vp else 0
            dp_str = (inv['diapago'] or "") if vp_val > 0 else ""

            ws.append([
                inv['aamm'],
                inv['numero'],
                inv['mensaje1'],
                round(inv['cant']) if inv['cant'] else 0,
                round(inv['valor']) if inv['valor'] else 0,
                round(tf) if tf else 0,
                dp_str,
                vp_val,
                f_saldo,
                est
            ])

            for c_idx in range(1, 11):
                cell = ws.cell(row=curr_row, column=c_idx)
                cell.border = border_thin
                if c_idx in (4, 5, 6, 8, 9):
                    cell.number_format = num_format
                    cell.alignment = align_right
                elif c_idx in (1, 2, 7, 10):
                    cell.alignment = align_center
                else:
                    cell.alignment = align_left

            curr_row += 1

        end_row = curr_row - 1

        # Fila de Totales
        ws.append([
            f"TOTALES EDIFICIO {hist['codigo']}", None, None, None, None,
            f"=SUM(F{start_row}:F{end_row})",
            None,
            f"=SUM(H{start_row}:H{end_row})",
            f"=SUM(I{start_row}:I{end_row})",
            None
        ])
        for c_idx in range(1, 11):
            cell = ws.cell(row=curr_row, column=c_idx)
            cell.fill = fill_total_gral
            cell.font = font_total_gral
            cell.border = border_thin
            if c_idx in (6, 8, 9):
                cell.number_format = num_format
                cell.alignment = align_right
            else:
                cell.alignment = align_left

        col_w = {
            1: 12, 2: 12, 3: 38, 4: 8, 5: 14,
            6: 16, 7: 14, 8: 16, 9: 16, 10: 14
        }
        for c_i, w in col_w.items():
            ws.column_dimensions[get_column_letter(c_i)].width = w

        wb.save(output_path)
        wb.close()

        if progress_callback:
            progress_callback(f"Reporte del edificio '{code}' generado con éxito.", 1.0)

        return {
            'codigo': hist['codigo'],
            'nomurban': hist['nomurban'],
            'total_facturas': hist['total_facturas'],
            'total_facturado': hist['total_facturado'],
            'total_pagado': hist['total_pagado'],
            'total_saldo': hist['total_saldo'],
            'output_path': output_path
        }
