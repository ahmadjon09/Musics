#!/usr/bin/env python3
"""Regenerate tgcloud/lib/texts-data.js from the legacy <repo>/i18n.py TEXTS.

Run from the repository root:  python3 Kuyim/bot/scripts/gen-texts.py
The legacy bot at the repo root stays untouched; this only reads it.
"""

import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("legacy_i18n", ROOT / "i18n.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

out = ROOT / "Kuyim/bot/tgcloud/lib/texts-data.js"
out.write_text(
    "// Bot texts in Uzbek, Russian and English — generated from the legacy\n"
    "// i18n.py TEXTS dict (same strings, same {placeholder} syntax).\n"
    "// Regenerate with: python3 Kuyim/bot/scripts/gen-texts.py (repo root)\n"
    "export const TEXTS = "
    + json.dumps(mod.TEXTS, ensure_ascii=False, indent=1, sort_keys=True)
    + ";\n",
    encoding="utf-8",
)
print(f"wrote {out} ({len(mod.TEXTS)} keys)")
