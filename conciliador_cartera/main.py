#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Punto de Entrada Principal - Lefacturamos App Conciliación y Cartera
-------------------------------------------------------------------
Inicia la aplicación de escritorio y configura el entorno.
"""

import os
import sys

# Asegurar que el directorio de la aplicación esté en el path
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from gui import LefacturamosApp

def main():
    app = LefacturamosApp()
    icon_path = os.path.join(current_dir, "app_icon.ico")
    if os.path.exists(icon_path):
        try:
            app.iconbitmap(icon_path)
        except Exception:
            pass
    app.mainloop()

if __name__ == "__main__":
    main()
