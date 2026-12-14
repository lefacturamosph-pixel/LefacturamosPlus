#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interfaz Gráfica de Usuario (GUI) - Lefacturamos Conciliación y Cartera
----------------------------------------------------------------------
Aplicación de escritorio nativa para Windows con pestañas interactivas:
1. Conciliación Bancaria (Bancolombia ↔ Deuda General).
2. Consulta de Historial de Deuda por Edificio (de más antiguo a más reciente).
3. Consolidado Detallado y Resumen por Saldo Ascendente con fórmulas de Excel.
"""

import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import re
import sys
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Optional, Dict, Any

try:
    from PIL import Image, ImageDraw, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Habilitar soporte High-DPI en Windows
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except (AttributeError, OSError):
    pass

from engine import CarteraEngine, to_float


def _create_building_icon(multi: bool = False, size: int = 20):
    """Genera un icono nítido de 1 edificio (4 dígitos) o varios edificios (2 dígitos)."""
    if not HAS_PIL:
        return None
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if multi:
        # Edificio trasero izquierdo
        draw.rectangle([4 * scale, 5 * scale, 11 * scale, 18 * scale], fill=(210, 232, 255, 255))
        # Edificio delantero derecho
        draw.rectangle([9 * scale, 2 * scale, 17 * scale, 18 * scale], fill=(255, 255, 255, 255))
        # Ventanas izquierdo
        for wy in (7, 10, 13):
            draw.rectangle([5.5 * scale, wy * scale, 7.5 * scale, (wy + 1.5) * scale], fill=(31, 78, 121, 255))
        # Ventanas derecho
        for wy in (4, 7, 10, 13):
            draw.rectangle([11 * scale, wy * scale, 12.5 * scale, (wy + 1.5) * scale], fill=(31, 78, 121, 255))
            draw.rectangle([14 * scale, wy * scale, 15.5 * scale, (wy + 1.5) * scale], fill=(31, 78, 121, 255))
    else:
        # Un solo edificio centrado
        draw.rectangle([5 * scale, 2 * scale, 15 * scale, 18 * scale], fill=(255, 255, 255, 255))
        for wy in (4, 7, 10, 13):
            draw.rectangle([7 * scale, wy * scale, 9 * scale, (wy + 1.5) * scale], fill=(30, 132, 73, 255))
            draw.rectangle([11 * scale, wy * scale, 13 * scale, (wy + 1.5) * scale], fill=(30, 132, 73, 255))
        # Puerta
        draw.rectangle([8.8 * scale, 15.5 * scale, 11.2 * scale, 18 * scale], fill=(30, 132, 73, 255))

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img)


class LefacturamosApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Lefacturamos - Conciliación Bancaria, Cartera y Reportes Consolidados")
        self.geometry("1180x760")
        self.minsize(980, 640)

        # Configurar colores y tema corporativo Lefacturamos
        self.color_primary = "#1F4E79"       # Azul oscuro corporativo
        self.color_primary_hover = "#163857"
        self.color_accent = "#2B78E4"        # Azul moderno
        self.color_subtotal = "#BDD7EE"      # Azul claro subtotales
        self.color_bg = "#F4F6F9"            # Fondo gris claro profesional
        self.color_card = "#FFFFFF"          # Blanco tarjetas
        self.color_text = "#2C3E50"          # Texto oscuro legible
        self.color_success = "#27AE60"       # Verde
        self.color_danger = "#C0392B"        # Rojo alerta de deuda
        self.color_warning = "#F39C12"

        self.configure(bg=self.color_bg)

        # Rutas por defecto (priorizar el consolidado oficial 2017-2026 si existe)
        candidate_files = [
            r"D:\Download\CARTERA LEFACTURAMOS\CARTERA Y BANCOS CONSOLIDADOS LEFACTURAMOS DESDE AGOSTO 2017-2026.xlsx",
            r"D:\Download\CARTERA PRUEBA CRUCE BANCARIO.xlsx",
            os.path.join(os.path.expanduser("~"), "Downloads", "CARTERA PRUEBA CRUCE BANCARIO.xlsx"),
        ]
        default_file = next((p for p in candidate_files if os.path.exists(p)), "")

        self.file_path_var = tk.StringVar(value=default_file)
        self.output_cons_var = tk.StringVar(
            value=r"D:\Download\CARTERA LEFACTURAMOS\CONSOLIDADO_CARTERA_Y_BANCOS_OFICIAL.xlsx"
            if os.path.exists(r"D:\Download\CARTERA LEFACTURAMOS")
            else os.path.join(os.path.expanduser("~"), "Downloads", "CONSOLIDADO_CARTERA_Y_BANCOS_OFICIAL.xlsx")
        )

        self.engine: Optional[CarteraEngine] = None
        self.all_buildings_summary = []
        self._icon_varios = _create_building_icon(multi=True, size=18)
        self._icon_uno = _create_building_icon(multi=False, size=18)

        self._setup_styles()
        self._build_header()
        self._build_quick_actions()
        self._build_notebook()
        self._build_statusbar()

        # Si existe el archivo por defecto, cargarlo automáticamente en segundo plano
        if self.file_path_var.get() and os.path.exists(self.file_path_var.get()):
            self.after(500, self.load_data_thread)

    def _setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure("TNotebook", background=self.color_bg, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background="#DCE4EC",
            foreground=self.color_text,
            padding=[16, 8],
            font=("Segoe UI", 10, "bold"),
            borderwidth=0
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", self.color_primary)],
            foreground=[("selected", "#FFFFFF")]
        )

        style.configure("Card.TFrame", background=self.color_card, relief="flat", borderwidth=1)
        style.configure("TProgressbar", thickness=8, troughcolor="#E0E6ED", background=self.color_accent)

        style.configure(
            "Treeview.Heading",
            font=("Segoe UI", 9, "bold"),
            background="#EAEEF3",
            foreground=self.color_text,
            padding=[4, 6]
        )
        style.configure("Treeview", font=("Segoe UI", 9), rowheight=24, borderwidth=0)
        style.map("Treeview", background=[("selected", "#C7D8EB")], foreground=[("selected", "#000000")])

    def _build_header(self):
        header_frame = tk.Frame(self, bg=self.color_primary, height=64)
        header_frame.pack(fill=tk.X, side=tk.TOP)

        title_lbl = tk.Label(
            header_frame,
            text="LEFACTURAMOS | Sistema Integral de Cartera y Conciliación Bancaria",
            font=("Segoe UI", 14, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF"
        )
        title_lbl.pack(side=tk.LEFT, padx=20, pady=12)

        subtitle_lbl = tk.Label(
            header_frame,
            text="Bancolombia ↔ Deuda General | Consultas de Historial | Reportes Oficiales",
            font=("Segoe UI", 9),
            bg=self.color_primary,
            fg="#BDD7EE"
        )
        subtitle_lbl.pack(side=tk.RIGHT, padx=20, pady=16)

    def _build_quick_actions(self):
        """Barra superior destacada con los 2 iconos de exportación rápida por edificios."""
        quick_frame = tk.Frame(self, bg="#FFFFFF", padx=14, pady=8, borderwidth=1, relief="solid")
        quick_frame.pack(fill=tk.X, side=tk.TOP, padx=16, pady=(8, 0))

        tk.Label(
            quick_frame,
            text="EXPORTACIÓN A EXCEL POR EDIFICIOS:",
            font=("Segoe UI", 10, "bold"),
            bg="#FFFFFF",
            fg=self.color_primary
        ).pack(side=tk.LEFT, padx=(4, 14))

        # Icono 1: Varios Edificios (2 Primeros Dígitos Alfanuméricos)
        btn_varios_kwargs = dict(
            text=" Varios Edificios (2 Dígitos)" if self._icon_varios else "[2D] Varios Edificios (2 Dígitos)",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF",
            activebackground=self.color_primary_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            padx=14,
            pady=4,
            cursor="hand2",
            command=self.open_dialog_export_varios_edificios
        )
        if self._icon_varios:
            btn_varios_kwargs["image"] = self._icon_varios
            btn_varios_kwargs["compound"] = tk.LEFT
        self.btn_icon_varios = tk.Button(quick_frame, **btn_varios_kwargs)
        self.btn_icon_varios.pack(side=tk.LEFT, padx=6)

        # Icono 2: Un Solo Edificio (4 Dígitos Alfanuméricos)
        btn_uno_kwargs = dict(
            text=" Un Solo Edificio (4 Dígitos)" if self._icon_uno else "[4D] Un Solo Edificio (4 Dígitos)",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_success,
            fg="#FFFFFF",
            activebackground="#1E8449",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=14,
            pady=4,
            cursor="hand2",
            command=self.open_dialog_export_un_edificio
        )
        if self._icon_uno:
            btn_uno_kwargs["image"] = self._icon_uno
            btn_uno_kwargs["compound"] = tk.LEFT
        self.btn_icon_uno = tk.Button(quick_frame, **btn_uno_kwargs)
        self.btn_icon_uno.pack(side=tk.LEFT, padx=6)

        tk.Label(
            quick_frame,
            text="◄ Haga clic para exportar por los 2 primeros caracteres (grupo) o 4 caracteres (edificio alfanumérico)",
            font=("Segoe UI", 8, "italic"),
            bg="#FFFFFF",
            fg="#666666"
        ).pack(side=tk.LEFT, padx=(10, 4))

    def _build_notebook(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)

        # Tab 1: Conciliación Bancaria
        self.tab_conciliacion = tk.Frame(self.notebook, bg=self.color_bg)
        self.notebook.add(self.tab_conciliacion, text="  1. Conciliación Bancaria  ")
        self._build_tab_conciliacion()

        # Tab 2: Consulta Historial Edificio
        self.tab_consulta = tk.Frame(self.notebook, bg=self.color_bg)
        self.notebook.add(self.tab_consulta, text="  2. Consulta de Deuda por Edificio  ")
        self._build_tab_consulta()

        # Tab 3: Consolidado Detallado y Resumen
        self.tab_consolidado = tk.Frame(self.notebook, bg=self.color_bg)
        self.notebook.add(self.tab_consolidado, text="  3. Consolidado y Resumen por Saldo  ")
        self._build_tab_consolidado()

    def _build_statusbar(self):
        self.status_bar = tk.Frame(self, bg="#FFFFFF", height=28, borderwidth=1, relief="solid")
        self.status_bar.pack(fill=tk.X, side=tk.BOTTOM)

        self.status_lbl = tk.Label(
            self.status_bar,
            text="Listo. Seleccione un archivo para comenzar.",
            font=("Segoe UI", 9),
            bg="#FFFFFF",
            fg="#555555"
        )
        self.status_lbl.pack(side=tk.LEFT, padx=12, pady=4)

        self.progress_bar = ttk.Progressbar(self.status_bar, mode="determinate", length=220)
        self.progress_bar.pack(side=tk.RIGHT, padx=12, pady=4)

    # ==============================================================================
    # PESTAÑA 1: CONCILIACIÓN BANCARIA
    # ==============================================================================
    def _build_tab_conciliacion(self):
        # 1. Selector de Archivo
        file_frame = tk.LabelFrame(
            self.tab_conciliacion,
            text=" Archivo Excel de Cartera y Cruce Bancario ",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_card,
            fg=self.color_primary,
            padx=14, pady=10
        )
        file_frame.pack(fill=tk.X, padx=8, pady=8)

        tk.Label(file_frame, text="Ruta del Archivo:", font=("Segoe UI", 9, "bold"), bg=self.color_card).pack(side=tk.LEFT, padx=4)
        path_entry = tk.Entry(file_frame, textvariable=self.file_path_var, font=("Segoe UI", 9), width=75)
        path_entry.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)

        browse_btn = tk.Button(
            file_frame,
            text="Examinar...",
            font=("Segoe UI", 9),
            command=self.browse_source_file,
            bg="#EAEAEA",
            relief="groove"
        )
        browse_btn.pack(side=tk.LEFT, padx=4)

        load_btn = tk.Button(
            file_frame,
            text="↺ Cargar Datos",
            font=("Segoe UI", 9, "bold"),
            bg="#3498DB",
            fg="#FFFFFF",
            relief="flat",
            padx=10,
            command=self.load_data_thread
        )
        load_btn.pack(side=tk.LEFT, padx=6)

        reconcile_btn = tk.Button(
            file_frame,
            text="⚡ Ejecutar Conciliación Inteligente",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_accent,
            fg="#FFFFFF",
            relief="flat",
            padx=12,
            command=self.run_reconciliation_thread
        )
        reconcile_btn.pack(side=tk.LEFT, padx=6)

        save_btn = tk.Button(
            file_frame,
            text="Guardar Excel Actualizado",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_success,
            fg="#FFFFFF",
            relief="flat",
            padx=10,
            command=self.save_reconciled_thread
        )
        save_btn.pack(side=tk.LEFT, padx=6)

        # 2. Tarjetas KPI de Resumen
        kpi_frame = tk.Frame(self.tab_conciliacion, bg=self.color_bg)
        kpi_frame.pack(fill=tk.X, padx=8, pady=6)

        self.kpi_total_pagos = self._create_kpi_card(kpi_frame, "Movimientos Banco", "0", "#2C3E50")
        self.kpi_conciliados = self._create_kpi_card(kpi_frame, "Pagos Conciliados", "0 (0%)", self.color_success)
        self.kpi_valor_conciliado = self._create_kpi_card(kpi_frame, "Monto Conciliado", "$0", self.color_primary)
        self.kpi_edificios = self._create_kpi_card(kpi_frame, "Edificios Identificados", "0", "#8E44AD")
        self.kpi_facturas_pag = self._create_kpi_card(kpi_frame, "Facturas Amortizadas", "0", "#D35400")

        # 3. Tabla de Vista Previa de Movimientos Bancarios Conciliados
        table_frame = tk.Frame(self.tab_conciliacion, bg=self.color_card)
        table_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)

        columns = ("fecha", "doc", "descripcion", "referencia", "valor", "pertenencia", "estado")
        self.tree_banco = ttk.Treeview(table_frame, columns=columns, show="headings", height=14)

        self.tree_banco.heading("fecha", text="Fecha")
        self.tree_banco.heading("doc", text="Documento")
        self.tree_banco.heading("descripcion", text="Descripción Bancaria")
        self.tree_banco.heading("referencia", text="Referencia")
        self.tree_banco.heading("valor", text="Valor Pago")
        self.tree_banco.heading("pertenencia", text="Pertenencia (Código Edificio)")
        self.tree_banco.heading("estado", text="Estado Cruce")

        self.tree_banco.column("fecha", width=95, anchor="center")
        self.tree_banco.column("doc", width=110, anchor="w")
        self.tree_banco.column("descripcion", width=330, anchor="w")
        self.tree_banco.column("referencia", width=170, anchor="w")
        self.tree_banco.column("valor", width=120, anchor="e")
        self.tree_banco.column("pertenencia", width=160, anchor="center")
        self.tree_banco.column("estado", width=110, anchor="center")

        sb_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree_banco.yview)
        self.tree_banco.configure(yscrollcommand=sb_y.set)
        self.tree_banco.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb_y.pack(side=tk.RIGHT, fill=tk.Y)

    def _create_kpi_card(self, parent, title: str, init_val: str, color: str):
        card = tk.Frame(parent, bg=self.color_card, padx=12, pady=8, relief="solid", borderwidth=1)
        card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4)

        t_lbl = tk.Label(card, text=title, font=("Segoe UI", 8, "bold"), bg=self.color_card, fg="#7F8C8D")
        t_lbl.pack(anchor="w")

        v_lbl = tk.Label(card, text=init_val, font=("Segoe UI", 13, "bold"), bg=self.color_card, fg=color)
        v_lbl.pack(anchor="w", pady=(2, 0))

        return v_lbl

    # ==============================================================================
    # PESTAÑA 2: CONSULTA DE HISTORIAL POR EDIFICIO
    # ==============================================================================
    def _build_tab_consulta(self):
        # 1. Buscador y Selector de Edificio
        search_frame = tk.LabelFrame(
            self.tab_consulta,
            text=" Consulta de Cartera e Historial por Edificio ",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_card,
            fg=self.color_primary,
            padx=14, pady=8
        )
        search_frame.pack(fill=tk.X, padx=8, pady=8)

        tk.Label(
            search_frame,
            text="Buscar Edificio (Código, Nombre o NIT):",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_card
        ).pack(side=tk.LEFT, padx=4)

        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(search_frame, textvariable=self.search_var, font=("Segoe UI", 10), width=35)
        self.search_entry.pack(side=tk.LEFT, padx=8)
        self.search_entry.bind("<Return>", lambda e: self.do_search_building())

        btn_buscar = tk.Button(
            search_frame,
            text="Buscar",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF",
            relief="flat",
            padx=12,
            command=self.do_search_building
        )
        btn_buscar.pack(side=tk.LEFT, padx=6)

        # Desplegable rápido de edificios
        tk.Label(search_frame, text="O seleccionar de la lista:", font=("Segoe UI", 9), bg=self.color_card).pack(side=tk.LEFT, padx=(16, 4))
        self.combo_edificios = ttk.Combobox(search_frame, width=42, state="readonly")
        self.combo_edificios.pack(side=tk.LEFT, padx=4)
        self.combo_edificios.bind("<<ComboboxSelected>>", self.on_building_selected)

        btn_export_hist = tk.Button(
            search_frame,
            text="Exportar Seleccionado",
            font=("Segoe UI", 9, "bold"),
            bg="#3498DB",
            fg="#FFFFFF",
            relief="flat",
            padx=8,
            command=self.export_building_history_excel
        )
        btn_export_hist.pack(side=tk.RIGHT, padx=4)

        btn_exp_uno_tab_kw = dict(
            text=" 1 Edificio (4 Dígitos)" if self._icon_uno else "[4D] 1 Edificio (4 Dígitos)",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_success,
            fg="#FFFFFF",
            relief="flat",
            padx=8,
            command=self.open_dialog_export_un_edificio
        )
        if self._icon_uno:
            btn_exp_uno_tab_kw["image"] = self._icon_uno
            btn_exp_uno_tab_kw["compound"] = tk.LEFT
        btn_exp_uno_tab = tk.Button(search_frame, **btn_exp_uno_tab_kw)
        btn_exp_uno_tab.pack(side=tk.RIGHT, padx=4)

        btn_exp_varios_tab_kw = dict(
            text=" Varios (2 Dígitos)" if self._icon_varios else "[2D] Varios (2 Dígitos)",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF",
            relief="flat",
            padx=8,
            command=self.open_dialog_export_varios_edificios
        )
        if self._icon_varios:
            btn_exp_varios_tab_kw["image"] = self._icon_varios
            btn_exp_varios_tab_kw["compound"] = tk.LEFT
        btn_exp_varios_tab = tk.Button(search_frame, **btn_exp_varios_tab_kw)
        btn_exp_varios_tab.pack(side=tk.RIGHT, padx=4)

        # 2. Tarjeta con Información del Edificio Seleccionado
        self.card_info_frame = tk.Frame(self.tab_consulta, bg=self.color_card, padx=14, pady=10, relief="solid", borderwidth=1)
        self.card_info_frame.pack(fill=tk.X, padx=8, pady=4)

        # Sub-fila 1: Nombre, Código, NIT, Contacto
        info_col1 = tk.Frame(self.card_info_frame, bg=self.color_card)
        info_col1.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.lbl_b_nom = tk.Label(info_col1, text="Seleccione un edificio para consultar su historial de facturación", font=("Segoe UI", 12, "bold"), bg=self.color_card, fg=self.color_primary)
        self.lbl_b_nom.pack(anchor="w")

        self.lbl_b_details = tk.Label(info_col1, text="Código: --- | NIT: --- | Tel: --- | Dirección: ---", font=("Segoe UI", 9), bg=self.color_card, fg="#555555")
        self.lbl_b_details.pack(anchor="w", pady=(2, 0))

        # Sub-fila 2: Cifras de Totales
        info_col2 = tk.Frame(self.card_info_frame, bg=self.color_card)
        info_col2.pack(side=tk.RIGHT, padx=10)

        self.lbl_total_facturado = tk.Label(info_col2, text="Facturado: $0", font=("Segoe UI", 9, "bold"), bg=self.color_card, fg="#2C3E50")
        self.lbl_total_facturado.pack(anchor="e")

        self.lbl_total_pagado = tk.Label(info_col2, text="Pagado: $0", font=("Segoe UI", 9, "bold"), bg=self.color_card, fg=self.color_success)
        self.lbl_total_pagado.pack(anchor="e")

        self.lbl_total_saldo = tk.Label(info_col2, text="SALDO PENDIENTE: $0", font=("Segoe UI", 12, "bold"), bg=self.color_card, fg=self.color_danger)
        self.lbl_total_saldo.pack(anchor="e", pady=(2, 0))

        # 3. Tabla del Historial Cronológico de Facturas
        lbl_table_header = tk.Label(
            self.tab_consulta,
            text=" Historial de Facturas (Orden cronológico: del más viejo hasta el último mes facturado):",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_bg,
            fg=self.color_text
        )
        lbl_table_header.pack(anchor="w", padx=10, pady=(6, 2))

        table_hist_frame = tk.Frame(self.tab_consulta, bg=self.color_card)
        table_hist_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        h_cols = ("aamm", "numero", "mensaje1", "cant", "valor", "totfac", "diapago", "valorpago", "saldo", "estado")
        self.tree_hist = ttk.Treeview(table_hist_frame, columns=h_cols, show="headings", height=13)

        self.tree_hist.heading("aamm", text="Mes/Año (AAMM)")
        self.tree_hist.heading("numero", text="Factura N°")
        self.tree_hist.heading("mensaje1", text="Concepto / Facturación")
        self.tree_hist.heading("cant", text="Cant")
        self.tree_hist.heading("valor", text="Valor Unit.")
        self.tree_hist.heading("totfac", text="Total Factura")
        self.tree_hist.heading("diapago", text="Día Pago")
        self.tree_hist.heading("valorpago", text="Valor Pagado")
        self.tree_hist.heading("saldo", text="Saldo")
        self.tree_hist.heading("estado", text="Estado Factura")

        self.tree_hist.column("aamm", width=105, anchor="center")
        self.tree_hist.column("numero", width=95, anchor="center")
        self.tree_hist.column("mensaje1", width=290, anchor="w")
        self.tree_hist.column("cant", width=65, anchor="center")
        self.tree_hist.column("valor", width=85, anchor="e")
        self.tree_hist.column("totfac", width=110, anchor="e")
        self.tree_hist.column("diapago", width=100, anchor="center")
        self.tree_hist.column("valorpago", width=110, anchor="e")
        self.tree_hist.column("saldo", width=110, anchor="e")
        self.tree_hist.column("estado", width=105, anchor="center")

        sb_hy = ttk.Scrollbar(table_hist_frame, orient=tk.VERTICAL, command=self.tree_hist.yview)
        self.tree_hist.configure(yscrollcommand=sb_hy.set)
        self.tree_hist.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb_hy.pack(side=tk.RIGHT, fill=tk.Y)

    # ==============================================================================
    # PESTAÑA 3: CONSOLIDADO Y RESUMEN POR SALDO ASCENDENTE
    # ==============================================================================
    def _build_tab_consolidado(self):
        desc_frame = tk.LabelFrame(
            self.tab_consolidado,
            text=" Generación del Archivo Consolidado Oficial (Excel) ",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_card,
            fg=self.color_primary,
            padx=14, pady=10
        )
        desc_frame.pack(fill=tk.X, padx=8, pady=8)

        desc_text = (
            "Este módulo genera el archivo Excel con estructura completa y fórmulas vivas:\n"
            "• Pestaña 'Consolidado NITURBAN': Detallado por NITURBAN (incluyendo vacíos), "
            "ordenado por CODIGO → NITURBAN → AAMM (cronológico). Subtotales en AZUL CLARO (#BDD7EE) con "
            "fórmulas SUM(...) para VALOR, TOTFAC, VALORPAGO y SALDO. TOTAL GENERAL en AZUL OSCURO (#1F4E79). "
            "Primera fila congelada y formato numérico con separador de miles sin decimales.\n"
            "• Pestaña 'Resumen por Saldo Ascendente': Total final por CODIGO y NITURBAN ordenado en forma "
            "ascendente por SALDO con fórmulas de sumatoria y total general."
        )
        tk.Label(desc_frame, text=desc_text, font=("Segoe UI", 9), justify=tk.LEFT, bg=self.color_card, fg="#333333").pack(anchor="w", pady=4)

        # Selector de ruta de guardado
        out_frame = tk.Frame(desc_frame, bg=self.color_card)
        out_frame.pack(fill=tk.X, pady=(10, 4))

        tk.Label(out_frame, text="Guardar como:", font=("Segoe UI", 9, "bold"), bg=self.color_card).pack(side=tk.LEFT, padx=4)
        out_entry = tk.Entry(out_frame, textvariable=self.output_cons_var, font=("Segoe UI", 9), width=75)
        out_entry.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)

        browse_out_btn = tk.Button(
            out_frame,
            text="Cambiar Ruta...",
            font=("Segoe UI", 9),
            command=self.browse_output_file,
            bg="#EAEAEA",
            relief="groove"
        )
        browse_out_btn.pack(side=tk.LEFT, padx=4)

        gen_btn = tk.Button(
            out_frame,
            text="► Generar Libro Consolidado Excel",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF",
            relief="flat",
            padx=14,
            command=self.generate_consolidado_thread
        )
        gen_btn.pack(side=tk.LEFT, padx=8)

        open_btn = tk.Button(
            out_frame,
            text="Abrir en Excel",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_success,
            fg="#FFFFFF",
            relief="flat",
            padx=12,
            command=self.open_generated_excel
        )
        open_btn.pack(side=tk.LEFT, padx=4)

        # Tabla de Vista Previa del Resumen Ordenado por Saldo Ascendente
        lbl_res_header = tk.Label(
            self.tab_consolidado,
            text=" Vista Previa: Resumen por CODIGO y NITURBAN Ordenado Ascendente por Saldo:",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_bg,
            fg=self.color_text
        )
        lbl_res_header.pack(anchor="w", padx=10, pady=(8, 2))

        table_res_frame = tk.Frame(self.tab_consolidado, bg=self.color_card)
        table_res_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        r_cols = ("codigo", "niturban", "nomurban", "valor", "totfac", "valorpago", "saldo")
        self.tree_resumen = ttk.Treeview(table_res_frame, columns=r_cols, show="headings", height=14)

        self.tree_resumen.heading("codigo", text="Código")
        self.tree_resumen.heading("niturban", text="NIT Urban")
        self.tree_resumen.heading("nomurban", text="Nombre Copropiedad / Edificio")
        self.tree_resumen.heading("valor", text="Valor")
        self.tree_resumen.heading("totfac", text="Total Facturado")
        self.tree_resumen.heading("valorpago", text="Valor Pagado")
        self.tree_resumen.heading("saldo", text="Saldo Pendiente")

        self.tree_resumen.column("codigo", width=95, anchor="center")
        self.tree_resumen.column("niturban", width=130, anchor="center")
        self.tree_resumen.column("nomurban", width=380, anchor="w")
        self.tree_resumen.column("valor", width=110, anchor="e")
        self.tree_resumen.column("totfac", width=125, anchor="e")
        self.tree_resumen.column("valorpago", width=125, anchor="e")
        self.tree_resumen.column("saldo", width=135, anchor="e")

        sb_ry = ttk.Scrollbar(table_res_frame, orient=tk.VERTICAL, command=self.tree_resumen.yview)
        self.tree_resumen.configure(yscrollcommand=sb_ry.set)
        self.tree_resumen.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb_ry.pack(side=tk.RIGHT, fill=tk.Y)

    # ==============================================================================
    # CONTROLADORES Y LÓGICA DE NEGOCIO EN HILOS (BACKGROUND THREADS)
    # ==============================================================================
    def browse_source_file(self):
        f = filedialog.askopenfilename(
            title="Seleccionar Archivo Excel de Cartera",
            filetypes=[("Archivos Excel", "*.xlsx;*.xlsm;*.xls"), ("Todos los archivos", "*.*")]
        )
        if f:
            self.file_path_var.set(f)
            self.load_data_thread()

    def browse_output_file(self):
        f = filedialog.asksaveasfilename(
            title="Guardar Consolidado Oficial como...",
            defaultextension=".xlsx",
            filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")]
        )
        if f:
            self.output_cons_var.set(f)

    def set_status(self, text: str, progress: Optional[float] = None):
        def _update():
            self.status_lbl.config(text=text)
            if progress is not None:
                self.progress_bar['value'] = progress * 100
        self.after(0, _update)

    def load_data_thread(self):
        path = self.file_path_var.get()
        if not path or not os.path.exists(path):
            messagebox.showwarning("Archivo no encontrado", "Por favor seleccione un archivo Excel existente.")
            return

        def _worker():
            try:
                self.engine = CarteraEngine(path)
                self.engine.load_data(progress_callback=self.set_status)
                self.after(0, self._on_data_loaded)
            except Exception as e:
                self.set_status(f"Error al cargar: {str(e)}", 0)
                self.after(0, lambda: messagebox.showerror("Error al cargar archivo", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_data_loaded(self):
        self.set_status("Datos cargados correctamente.", 1.0)
        # Llenar selector de edificios en pestaña 2
        sorted_buildings = sorted(
            self.engine.buildings.values(),
            key=lambda x: (x['codigo'], x['nomurban'])
        )
        combo_vals = [f"{b['codigo']} - {b['nomurban']}" for b in sorted_buildings]
        self.combo_edificios['values'] = combo_vals
        if combo_vals:
            self.combo_edificios.current(0)
            self.on_building_selected()

        # Actualizar tabla de vista previa de Bancolombia
        self._populate_banco_preview()

        # Cargar tabla de resumen ascendente preliminar
        self._populate_resumen_preview()

    def run_reconciliation_thread(self):
        if not self.engine or not self.engine.is_loaded:
            messagebox.showinfo("Cargar datos", "Primero cargue los datos del archivo Excel.")
            return

        def _worker():
            try:
                stats = self.engine.reconcile(progress_callback=self.set_status)
                self.after(0, lambda: self._on_reconciled(stats))
            except Exception as e:
                self.set_status(f"Error en conciliación: {str(e)}", 0)
                self.after(0, lambda: messagebox.showerror("Error en Conciliación", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_reconciled(self, stats: Dict[str, Any]):
        total_b = stats['total_banco_pagos']
        conc = stats['banco_conciliados']
        pct = (conc / total_b * 100) if total_b > 0 else 0

        self.kpi_total_pagos.config(text=f"{total_b:,}")
        self.kpi_conciliados.config(text=f"{conc:,} ({pct:.1f}%)")
        self.kpi_valor_conciliado.config(text=f"${round(stats['total_valor_conciliado']):,}")
        self.kpi_edificios.config(text=f"{stats['edificios_afectados']:,}")
        self.kpi_facturas_pag.config(text=f"{stats['facturas_deuda_pagadas']:,}")

        self._populate_banco_preview()
        self._populate_resumen_preview()

        # Si hay un edificio actualmente consultado, refrescarlo
        if self.combo_edificios.get():
            self.on_building_selected()

        self.set_status("Conciliación completada con éxito.", 1.0)
        ask_save = messagebox.askyesno(
            "Conciliación Finalizada con Éxito",
            f"Se han identificado y conciliado exitosamente {conc:,} pagos ({pct:.1f}%).\n"
            f"Monto total asignado: ${round(stats['total_valor_conciliado']):,}\n"
            f"Edificios identificados: {stats['edificios_afectados']:,}\n"
            f"Facturas amortizadas en Deuda General: {stats['facturas_deuda_pagadas']:,}\n\n"
            "¿Desea GUARDAR Y APLICAR ahora mismo la columna PERTENENCIA y los abonos en el archivo Excel?\n\n"
            "• Pulse 'Sí' para escribir los cambios directamente en el Excel.\n"
            "• Pulse 'No' si prefiere guardarlo manualmente más tarde con el botón 'Guardar Excel Actualizado'."
        )
        if ask_save:
            self.save_reconciled_thread()

    def _populate_banco_preview(self):
        for item in self.tree_banco.get_children():
            self.tree_banco.delete(item)

        shown = 0
        for b in self.engine.bancolombia_rows:
            if b['valor'] <= 0:
                continue
            pert = b['pertenencia']
            estado = "✓ Conciliado" if pert else "• Pendiente"
            val_fmt = f"${round(b['valor']):,}"

            self.tree_banco.insert(
                "", tk.END,
                values=(b['fecha_str'], b['documento'], b['descripcion'], b['referencia'], val_fmt, pert, estado)
            )
            shown += 1
            if shown >= 500:  # Mostrar primeros 500 para máximo rendimiento
                break

    def _populate_resumen_preview(self):
        for item in self.tree_resumen.get_children():
            self.tree_resumen.delete(item)

        resumen = self.engine.get_all_buildings_summary_ascending()
        for r in resumen[:400]:
            val_fmt = f"${round(r['valor']):,}"
            tot_fmt = f"${round(r['totfac']):,}"
            pag_fmt = f"${round(r['valorpago']):,}"
            saldo_fmt = f"${round(r['saldo']):,}"

            self.tree_resumen.insert(
                "", tk.END,
                values=(r['codigo'], r['niturban'] or "", r['nomurban'], val_fmt, tot_fmt, pag_fmt, saldo_fmt)
            )

    def save_reconciled_thread(self):
        if not self.engine or not self.engine.is_loaded:
            messagebox.showinfo("Cargar datos", "No hay datos cargados para guardar.")
            return

        out_path = self.file_path_var.get()
        confirm = messagebox.askyesno(
            "Confirmar Guardado",
            f"¿Desea actualizar el archivo Excel original?\n\n{out_path}\n\n"
            "Se actualizarán:\n"
            "- BANCOLOMBIA: Columna I ('PERTENENCIA') con códigos de edificio\n"
            "- DEUDA GENERAL: Columnas Y ('DIAPAGO'), Z ('VALORPAGO') y AD ('SALDO')\n\n"
            "(Asegúrese de tener el archivo cerrado en Microsoft Excel antes de continuar)."
        )
        if not confirm:
            return

        def _worker():
            try:
                self.engine.save_reconciled_workbook(out_path, progress_callback=self.set_status)
                self.after(0, lambda: messagebox.showinfo(
                    "Guardado Exitoso",
                    "¡El archivo Excel ha sido actualizado con éxito!\n\n"
                    "La columna PERTENENCIA en Bancolombia y los pagos en Deuda General han quedado guardados."
                ))
            except PermissionError as pe:
                self.set_status("Error: Archivo abierto en Excel.", 0)
                def _handle_locked():
                    ans = messagebox.askyesno(
                        "Archivo Abierto en Excel",
                        f"El archivo está abierto en Microsoft Excel:\n{out_path}\n\n"
                        "¿Desea guardarlo con un nuevo nombre (por ejemplo copia conciliada)?"
                    )
                    if ans:
                        base, ext = os.path.splitext(out_path)
                        new_target = filedialog.asksaveasfilename(
                            title="Guardar Copia Conciliada",
                            initialfile=f"{os.path.basename(base)}_CONCILIADO{ext}",
                            defaultextension=ext or ".xlsx",
                            filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")]
                        )
                        if new_target:
                            self.file_path_var.set(new_target)
                            def _worker_copy():
                                try:
                                    self.engine.save_reconciled_workbook(new_target, progress_callback=self.set_status)
                                    self.after(0, lambda: messagebox.showinfo("Guardado Exitoso", f"Archivo guardado exitosamente en:\n{new_target}"))
                                except Exception as err:
                                    self.set_status(f"Error al guardar copia: {str(err)}", 0)
                                    self.after(0, lambda: messagebox.showerror("Error al Guardar", str(err)))
                            threading.Thread(target=_worker_copy, daemon=True).start()
                self.after(0, _handle_locked)
            except Exception as e:
                self.set_status(f"Error al guardar: {str(e)}", 0)
                self.after(0, lambda: messagebox.showerror("Error al Guardar", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def do_search_building(self):
        q = self.search_var.get().strip()
        if not q:
            return
        hist = self.engine.get_building_history(q)
        if not hist:
            messagebox.showinfo("No encontrado", f"No se encontró ningún edificio con '{q}'.")
            return

        self._render_building_history(hist)

    def on_building_selected(self, event=None):
        sel = self.combo_edificios.get()
        if not sel:
            return
        cod = sel.split(" - ")[0].strip()
        hist = self.engine.get_building_history(cod)
        if hist:
            self._render_building_history(hist)

    def _render_building_history(self, hist: Dict[str, Any]):
        self.lbl_b_nom.config(text=f"{hist['codigo']} — {hist['nomurban']}")
        self.lbl_b_details.config(
            text=f"NIT: {hist['niturban'] or 'N/A'}  |  Tel: {hist['nomtel'] or 'N/A'}  |  Dirección: {hist['direc'] or 'N/A'}  |  Total Facturas: {hist['total_facturas']}"
        )

        self.lbl_total_facturado.config(text=f"Total Facturado: ${round(hist['total_facturado']):,}")
        self.lbl_total_pagado.config(text=f"Total Pagado: ${round(hist['total_pagado']):,}")

        saldo = hist['total_saldo']
        saldo_fmt = f"${round(saldo):,}"
        if saldo > 0:
            self.lbl_total_saldo.config(text=f"SALDO PENDIENTE: {saldo_fmt}", fg=self.color_danger)
        elif saldo < 0:
            self.lbl_total_saldo.config(text=f"SALDO A FAVOR: {saldo_fmt}", fg="#2980B9")
        else:
            self.lbl_total_saldo.config(text=f"AL DÍA: {saldo_fmt}", fg=self.color_success)

        # Cargar facturas en la tabla cronológica
        for item in self.tree_hist.get_children():
            self.tree_hist.delete(item)

        for inv in hist['invoices']:
            tf = inv['totfac']
            vp = inv['valorpago']
            sd = tf - vp

            if sd <= 0:
                est = "✓ Pagada"
            elif vp > 0:
                est = "! Parcial"
            else:
                est = "• Pendiente"

            vp_round = round(vp) if vp else 0
            dp_display = (inv['diapago'] or "") if vp_round > 0 else ""

            self.tree_hist.insert(
                "", tk.END,
                values=(
                    inv['aamm'],
                    inv['numero'],
                    inv['mensaje1'],
                    round(inv['cant']),
                    f"${round(inv['valor']):,}",
                    f"${round(tf):,}",
                    dp_display,
                    f"${vp_round:,}",
                    f"${round(sd):,}",
                    est
                )
            )

    def export_building_history_excel(self):
        sel = self.combo_edificios.get()
        if not sel:
            messagebox.showinfo("Seleccionar", "Primero seleccione un edificio.")
            return

        cod = sel.split(" - ")[0].strip()
        hist = self.engine.get_building_history(cod)
        if not hist:
            return

        def_filename = f"Reporte_Edificio_{hist['codigo']}_{re.sub(r'[^A-Za-z0-9]', '_', hist['nomurban'])[:25]}.xlsx"
        save_path = filedialog.asksaveasfilename(
            title="Exportar Consolidado del Edificio",
            initialfile=def_filename,
            defaultextension=".xlsx",
            filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")]
        )
        if not save_path:
            return

        try:
            self.engine.export_single_building_excel(hist['codigo'], save_path, progress_callback=self.set_status)
            ans = messagebox.askyesno("Exportado", f"Consolidado del edificio {hist['codigo']} exportado correctamente a:\n{save_path}\n\n¿Desea abrir el archivo en Excel?")
            if ans:
                os.startfile(save_path)
        except Exception as e:
            messagebox.showerror("Error al Exportar", str(e))

    def generate_consolidado_thread(self):
        if not self.engine or not self.engine.is_loaded:
            messagebox.showinfo("Cargar datos", "Primero cargue los datos del archivo Excel.")
            return

        out_path = self.output_cons_var.get()
        if not out_path:
            messagebox.showwarning("Ruta inválida", "Indique una ruta válida para guardar el archivo.")
            return

        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        def _worker():
            try:
                self.engine.generate_consolidado_excel(out_path, progress_callback=self.set_status)
                self.after(0, lambda: messagebox.showinfo(
                    "Libro Consolidado Generado",
                    f"¡El libro consolidado oficial ha sido generado con éxito!\n\n"
                    f"Ubicación:\n{out_path}\n\n"
                    "Incluye:\n"
                    "1. 'Consolidado NITURBAN' (Detalle cronológico, subtotales en azul claro y total general con fórmulas vivas).\n"
                    "2. 'Resumen por Saldo Ascendente' (Totales agrupados de menor a mayor saldo)."
                ))
            except Exception as e:
                self.set_status(f"Error al generar consolidado: {str(e)}", 0)
                self.after(0, lambda: messagebox.showerror("Error al Generar", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def open_generated_excel(self):
        out_path = self.output_cons_var.get()
        if os.path.exists(out_path):
            try:
                os.startfile(out_path)
            except Exception as e:
                messagebox.showerror("Error al abrir", f"No se pudo abrir el archivo:\n{e}")
        else:
            messagebox.showwarning("Archivo no encontrado", f"El archivo aún no ha sido generado en:\n{out_path}")

    def open_dialog_export_varios_edificios(self):
        """
        Diálogo interactivo para exportar varios edificios especificando los 2 primeros
        dígitos o caracteres alfanuméricos del CODIGO (ej: 01, 23, 89, B1, 0C, 2A).
        """
        if not self.engine or not self.engine.is_loaded:
            messagebox.showinfo("Cargar Datos", "Primero debe cargar los datos del archivo Excel.")
            return

        dialog = tk.Toplevel(self)
        dialog.title("Exportar Varios Edificios (2 Primeros Dígitos)")
        dialog.geometry("580x400")
        dialog.minsize(520, 350)
        dialog.transient(self)
        dialog.grab_set()
        dialog.configure(bg=self.color_bg)

        # Header
        top_f = tk.Frame(dialog, bg=self.color_primary, padx=16, pady=12)
        top_f.pack(fill=tk.X)
        tk.Label(
            top_f,
            text="Exportar Grupo de Edificios (2 Primeros Dígitos Alfanuméricos)",
            font=("Segoe UI", 12, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF"
        ).pack(anchor="w")
        tk.Label(
            top_f,
            text="Genera Excel consolidado por NITURBAN con fórmulas vivas, subtotales y Resumen por Saldo Ascendente.",
            font=("Segoe UI", 9),
            bg=self.color_primary,
            fg="#BDD7EE"
        ).pack(anchor="w", pady=(2, 0))

        # Body
        body_f = tk.Frame(dialog, bg=self.color_card, padx=16, pady=16, relief="solid", borderwidth=1)
        body_f.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

        from collections import Counter
        prefixes = Counter()
        for cod, binfo in self.engine.buildings.items():
            if len(cod) >= 2:
                prefixes[cod[:2].upper()] += 1

        prefix_list = [f"{p} ({count} edificios)" for p, count in sorted(prefixes.items())]

        tk.Label(
            body_f,
            text="Ingrese o seleccione los 2 primeros dígitos/caracteres (alfanuméricos):",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_card,
            fg=self.color_text
        ).pack(anchor="w")

        inp_frame = tk.Frame(body_f, bg=self.color_card)
        inp_frame.pack(fill=tk.X, pady=(10, 10))

        pref_var = tk.StringVar()
        entry_pref = tk.Entry(inp_frame, textvariable=pref_var, font=("Segoe UI", 11, "bold"), width=8, justify="center")
        entry_pref.pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(inp_frame, text="O seleccionar:", font=("Segoe UI", 9), bg=self.color_card).pack(side=tk.LEFT, padx=(0, 6))
        combo_p = ttk.Combobox(inp_frame, values=prefix_list, state="readonly", width=30)
        combo_p.pack(side=tk.LEFT)

        lbl_info = tk.Label(
            body_f,
            text="Escriba 2 caracteres (ej: 72, B1, 23, 89, 01, 0C, 2A...) para ver los edificios coincidentes...",
            font=("Segoe UI", 9),
            bg=self.color_card,
            fg="#555555",
            justify=tk.LEFT,
            wraplength=520
        )
        lbl_info.pack(fill=tk.X, pady=(6, 12))

        def update_preview(*args):
            p = pref_var.get().strip().upper()
            if len(p) >= 2:
                matched = [
                    cod for cod, b in self.engine.buildings.items()
                    if cod.upper().startswith(p) or any(str(inv.get('codurban', '')).strip().upper() == p for inv in b['invoices'])
                ]
                if matched:
                    sample_names = [f"{c} ({self.engine.buildings[c]['nomurban'][:18]})" for c in sorted(matched)[:3]]
                    dots = f" y {len(matched)-3} más..." if len(matched) > 3 else ""
                    lbl_info.config(
                        text=f"✓ Encontrados {len(matched)} edificios:\n" + ", ".join(sample_names) + dots,
                        fg=self.color_success
                    )
                else:
                    lbl_info.config(
                        text=f"× No se encontró ningún edificio con prefijo '{p}'.",
                        fg=self.color_danger
                    )
            else:
                lbl_info.config(text="Escriba los 2 primeros caracteres alfanuméricos del código...", fg="#555555")

        pref_var.trace_add("write", update_preview)

        def on_combo_select(event):
            sel = combo_p.get()
            if sel:
                val = sel.split(" ")[0].strip()
                pref_var.set(val)

        combo_p.bind("<<ComboboxSelected>>", on_combo_select)

        # Botones de Acción
        btn_box = tk.Frame(dialog, bg=self.color_bg, padx=14, pady=10)
        btn_box.pack(fill=tk.X, side=tk.BOTTOM)

        def do_export():
            p = pref_var.get().strip().upper()
            if len(p) < 2:
                messagebox.showwarning("Dígitos Requeridos", "Debe ingresar los 2 primeros dígitos o caracteres para exportar el grupo de edificios.", parent=dialog)
                return

            def_name = f"Consolidado_Prefijo_{p}.xlsx"
            save_path = filedialog.asksaveasfilename(
                parent=dialog,
                title=f"Guardar Reporte de Edificios Prefijo {p}",
                initialfile=def_name,
                defaultextension=".xlsx",
                filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")]
            )
            if not save_path:
                return

            dialog.destroy()
            self.set_status(f"Exportando edificios con prefijo '{p}'...", 0.2)

            def _worker():
                try:
                    res = self.engine.export_buildings_by_prefix_excel(p, save_path, progress_callback=self.set_status)
                    self.set_status(f"Reporte generado: {os.path.basename(save_path)}", 1.0)

                    def _ask_open():
                        ans = messagebox.askyesno(
                            "Exportación Exitosa",
                            f"¡El reporte del prefijo '{p}' fue generado con éxito!\n\n"
                            f"Edificios incluidos: {res['total_edificios']}\n"
                            f"Registros de detalle: {res['total_registros']}\n"
                            f"Archivo:\n{save_path}\n\n"
                            "¿Desea abrir el archivo en Excel ahora mismo?"
                        )
                        if ans:
                            os.startfile(save_path)

                    self.after(0, _ask_open)
                except Exception as ex:
                    self.set_status(f"Error al exportar: {str(ex)}", 0)
                    self.after(0, lambda: messagebox.showerror("Error al Exportar", str(ex)))

            threading.Thread(target=_worker, daemon=True).start()

        entry_pref.bind("<Return>", lambda e: do_export())

        btn_cancel = tk.Button(btn_box, text="Cancelar", font=("Segoe UI", 9), command=dialog.destroy, bg="#EAEAEA")
        btn_cancel.pack(side=tk.RIGHT, padx=4)

        btn_go = tk.Button(
            btn_box,
            text="► Generar Hoja de Excel",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF",
            relief="flat",
            padx=14,
            command=do_export
        )
        btn_go.pack(side=tk.RIGHT, padx=6)

        entry_pref.focus_set()

    def open_dialog_export_un_edificio(self):
        """
        Diálogo interactivo para exportar un único edificio especificando su código alfanumérico de 4 dígitos.
        """
        if not self.engine or not self.engine.is_loaded:
            messagebox.showinfo("Cargar Datos", "Primero debe cargar los datos del archivo Excel.")
            return

        dialog = tk.Toplevel(self)
        dialog.title("Exportar Un Solo Edificio (4 Dígitos Alfanuméricos)")
        dialog.geometry("580x400")
        dialog.minsize(520, 350)
        dialog.transient(self)
        dialog.grab_set()
        dialog.configure(bg=self.color_bg)

        # Header
        top_f = tk.Frame(dialog, bg=self.color_primary, padx=16, pady=12)
        top_f.pack(fill=tk.X)
        tk.Label(
            top_f,
            text="Exportar Un Solo Edificio (4 Dígitos Alfanuméricos)",
            font=("Segoe UI", 12, "bold"),
            bg=self.color_primary,
            fg="#FFFFFF"
        ).pack(anchor="w")
        tk.Label(
            top_f,
            text="Genera Excel consolidado por NITURBAN con fórmulas vivas, subtotales y Resumen por Saldo.",
            font=("Segoe UI", 9),
            bg=self.color_primary,
            fg="#BDD7EE"
        ).pack(anchor="w", pady=(2, 0))

        # Body
        body_f = tk.Frame(dialog, bg=self.color_card, padx=16, pady=16, relief="solid", borderwidth=1)
        body_f.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

        sorted_b = sorted(self.engine.buildings.values(), key=lambda x: (x['codigo'], x['nomurban']))
        b_list = [f"{b['codigo']} - {b['nomurban']}" for b in sorted_b]

        tk.Label(
            body_f,
            text="Ingrese el código alfanumérico de 4 dígitos del edificio:",
            font=("Segoe UI", 10, "bold"),
            bg=self.color_card,
            fg=self.color_text
        ).pack(anchor="w")

        inp_frame = tk.Frame(body_f, bg=self.color_card)
        inp_frame.pack(fill=tk.X, pady=(10, 10))

        cod_var = tk.StringVar()
        entry_cod = tk.Entry(inp_frame, textvariable=cod_var, font=("Segoe UI", 11, "bold"), width=10, justify="center")
        entry_cod.pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(inp_frame, text="O seleccionar:", font=("Segoe UI", 9), bg=self.color_card).pack(side=tk.LEFT, padx=(0, 6))
        combo_b = ttk.Combobox(inp_frame, values=b_list, state="readonly", width=36)
        combo_b.pack(side=tk.LEFT)

        lbl_info = tk.Label(
            body_f,
            text="Escriba los 4 dígitos/caracteres (ej: 7221, B102, 04C8, 05E1, 0126...) para consultar...",
            font=("Segoe UI", 9),
            bg=self.color_card,
            fg="#555555",
            justify=tk.LEFT,
            wraplength=520
        )
        lbl_info.pack(fill=tk.X, pady=(6, 12))

        def update_preview(*args):
            c = cod_var.get().strip().upper()
            if c:
                hist = self.engine.get_building_history(c)
                if hist:
                    lbl_info.config(
                        text=f"✓ Copropiedad: {hist['codigo']} — {hist['nomurban']}\n"
                             f"NIT: {hist['niturban'] or 'N/A'} | Facturas: {hist['total_facturas']} | Saldo: ${round(hist['total_saldo']):,}",
                        fg=self.color_success
                    )
                else:
                    lbl_info.config(
                        text=f"× No se encontró ningún edificio con código '{c}'.",
                        fg=self.color_danger
                    )
            else:
                lbl_info.config(text="Escriba el código alfanumérico de 4 dígitos del edificio...", fg="#555555")

        cod_var.trace_add("write", update_preview)

        def on_combo_select(event):
            sel = combo_b.get()
            if sel:
                val = sel.split(" - ")[0].strip()
                cod_var.set(val)

        combo_b.bind("<<ComboboxSelected>>", on_combo_select)

        # Botones de Acción
        btn_box = tk.Frame(dialog, bg=self.color_bg, padx=14, pady=10)
        btn_box.pack(fill=tk.X, side=tk.BOTTOM)

        def do_export():
            c = cod_var.get().strip().upper()
            if not c:
                messagebox.showwarning("Código Requerido", "Debe ingresar el código de 4 dígitos del edificio.", parent=dialog)
                return

            hist = self.engine.get_building_history(c)
            if not hist:
                messagebox.showerror("No Encontrado", f"No se encontró el edificio con código '{c}'.", parent=dialog)
                return

            safe_name = re.sub(r'[^A-Za-z0-9]', '_', hist['nomurban'])[:25]
            def_name = f"Consolidado_Edificio_{hist['codigo']}_{safe_name}.xlsx"

            save_path = filedialog.asksaveasfilename(
                parent=dialog,
                title=f"Guardar Consolidado del Edificio {hist['codigo']}",
                initialfile=def_name,
                defaultextension=".xlsx",
                filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")]
            )
            if not save_path:
                return

            dialog.destroy()
            self.set_status(f"Exportando edificio '{c}'...", 0.2)

            def _worker():
                try:
                    res = self.engine.export_single_building_excel(c, save_path, progress_callback=self.set_status)
                    self.set_status(f"Reporte generado: {os.path.basename(save_path)}", 1.0)

                    def _ask_open():
                        ans = messagebox.askyesno(
                            "Exportación Exitosa",
                            f"¡El reporte del edificio {res['codigo']} fue generado con éxito!\n\n"
                            f"Copropiedad: {res['nomurban']}\n"
                            f"Total facturas: {res['total_facturas']}\n"
                            f"Archivo:\n{save_path}\n\n"
                            "¿Desea abrir el archivo en Excel ahora mismo?"
                        )
                        if ans:
                            os.startfile(save_path)

                    self.after(0, _ask_open)
                except Exception as ex:
                    self.set_status(f"Error al exportar: {str(ex)}", 0)
                    self.after(0, lambda: messagebox.showerror("Error al Exportar", str(ex)))

            threading.Thread(target=_worker, daemon=True).start()

        entry_cod.bind("<Return>", lambda e: do_export())

        btn_cancel = tk.Button(btn_box, text="Cancelar", font=("Segoe UI", 9), command=dialog.destroy, bg="#EAEAEA")
        btn_cancel.pack(side=tk.RIGHT, padx=4)

        btn_go = tk.Button(
            btn_box,
            text="► Generar Hoja de Excel",
            font=("Segoe UI", 9, "bold"),
            bg=self.color_success,
            fg="#FFFFFF",
            relief="flat",
            padx=14,
            command=do_export
        )
        btn_go.pack(side=tk.RIGHT, padx=6)

        entry_cod.focus_set()


if __name__ == "__main__":
    app = LefacturamosApp()
    app.mainloop()
