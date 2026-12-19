"""Render one screenshot per view for the README gallery.

Run from the repository root, with the demo environment prepared so the
investments table shows prices and nothing hits the network:

    scripts/demo_env.sh
    HOME=/tmp/hledger-textual-demo uv run --with cairosvg python scripts/screenshots.py

Each view is exported as SVG with Textual's ``export_screenshot`` and, when
``cairosvg`` is importable, also converted to PNG next to it (that is what the
README embeds).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from hledger_textual.app import HledgerTuiApp

OUT_DIR = Path("screenshots")
JOURNAL = Path("examples/demo.journal")
SIZE = (120, 40)

# Textual's SVG export asks for Fira Code; substitute a font that is present
# on the machine and has the block/box glyphs the TUI uses.
FONT_SUBSTITUTIONS = (("Fira Code, monospace", "Menlo, monospace"),)

# (file name, keys to press in order, settle delay in seconds, closes with Esc)
VIEWS = [
    ("summary", ["1"], 3.0, False),
    ("accounts", ["2"], 2.0, False),
    ("transactions", ["3"], 2.0, False),
    ("budget", ["4"], 2.0, False),
    ("budget-overview", ["4", "o"], 2.5, True),
    ("recurring", ["5"], 2.0, False),
    ("reports", ["6"], 2.5, False),
    ("reports-chart", ["6", "c"], 2.5, True),
]


def _to_png(svg_path: Path) -> bool:
    """Convert *svg_path* to PNG when cairosvg is available.

    Returns True when the PNG was written; the SVG is then removed so only
    the image the README embeds stays on disk.
    """
    try:
        import cairosvg
    except ImportError:
        return False
    svg = svg_path.read_text(encoding="utf-8")
    for old, new in FONT_SUBSTITUTIONS:
        svg = svg.replace(old, new)
    cairosvg.svg2png(
        bytestring=svg.encode("utf-8"), write_to=str(svg_path.with_suffix(".png"))
    )
    svg_path.unlink()
    return True


async def main() -> None:
    """Capture every configured view into ``docs/screenshots``."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = HledgerTuiApp(journal_file=JOURNAL)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(delay=3.0)
        for name, keys, settle, modal in VIEWS:
            for key in keys:
                await pilot.press(key)
                await pilot.pause(delay=0.5)
            await pilot.pause(delay=settle)
            svg_path = OUT_DIR / f"{name}.svg"
            svg_path.write_text(app.export_screenshot(), encoding="utf-8")
            _to_png(svg_path)
            print(f"wrote {svg_path}")
            if modal:
                await pilot.press("escape")
                await pilot.pause(delay=1.0)


if __name__ == "__main__":
    asyncio.run(main())
