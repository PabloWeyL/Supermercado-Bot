# ======================
# Import
# ======================

"""Compatibilidad para integraciones que todavía importan el módulo anterior."""

import sys

from config import automate

sys.modules[__name__] = automate
