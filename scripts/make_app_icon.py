"""Render macos/FamilyAgent/Support/AppIcon.svg into AppIcon.icns (and a preview PNG).

    pip install pillow
    python scripts/make_app_icon.py

Uses headless Chromium via Playwright (npx playwright / pip playwright) to rasterize
the SVG at 1024px, then Pillow to write every size macOS needs (16-1024, @1x/@2x).
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SUPPORT = ROOT / "macos/FamilyAgent/Support"
SVG = SUPPORT / "AppIcon.svg"

RENDER_JS = """
const { chromium } = require('playwright');
const [svgPath, outPath] = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1024, height: 1024 }, deviceScaleFactor: 1 });
  const svg = require('fs').readFileSync(svgPath, 'utf8');
  await page.setContent(`<html><body style="margin:0;background:transparent">${svg}</body></html>`);
  await page.locator('svg').screenshot({ path: outPath, omitBackground: true });
  await browser.close();
})();
"""


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        js = Path(tmp) / "render.js"
        js.write_text(RENDER_JS)
        png = Path(tmp) / "icon.png"
        subprocess.run(["node", str(js), str(SVG), str(png)], check=True)
        img = Image.open(png).convert("RGBA")
    if img.size != (1024, 1024):
        sys.exit(f"unexpected render size {img.size}")
    img.save(SUPPORT / "AppIcon.icns")  # Pillow writes all standard ICNS sizes from the 1024px master
    img.save(SUPPORT / "AppIcon-1024.png")
    print(json.dumps({"icns": str((SUPPORT / "AppIcon.icns").relative_to(ROOT)), "bytes": (SUPPORT / "AppIcon.icns").stat().st_size}))


if __name__ == "__main__":
    main()
