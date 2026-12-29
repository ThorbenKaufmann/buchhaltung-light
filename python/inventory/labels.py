"""Inventory labels as ZPL for the Zebra ZD421 (300 dpi).

Layout on a 51 x 25 mm label (602 x 295 dots):

    ITC Embedded UG                  owner, small
    ||||||||||||||||||||||||||||     Code128 of the number, code set B
    INV0001                          number, large
    Lötstation Weller WT1            item name, cut to fit (empty in a series)

The barcode uses a fixed start code B (">:"), so its width is known in
advance: start + 7 characters + check character, 11 modules each, plus a
13-module stop = 112 modules. At 4 dots per module (0.34 mm) that is 448
dots and leaves 83 dots (7 mm) quiet zone on either side.
"""

import socket
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILE = ROOT / "config" / "inventory.yaml"

MODULE = 4
BAR_HEIGHT = 120
BARCODE_MODULES = 112

# Average width of Zebra font 0 per dot of height; slightly generous, so a
# cut line never runs into the margin.
FONT0_WIDTH = 0.52

LABELARY = "http://api.labelary.com/v1/printers/{dpmm}dpmm/labels/{w:.3f}x{h:.3f}/0/"


def load_config() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def dots(mm: float, dpi: int) -> int:
    return round(mm / 25.4 * dpi)


def escape(text: str) -> str:
    """Make ZPL control characters harmless inside ^FD (used with ^FH\\)."""
    return text.replace("\\", "\\5C").replace("^", "\\5E").replace("~", "\\7E")


def fit(text: str, height: int, width: int) -> str:
    """Cut text so that it fits into width dots at the given font height."""
    max_chars = int(width / (height * FONT0_WIDTH))
    if len(text) <= max_chars:
        return text
    return text[: max(max_chars - 3, 0)].rstrip() + "..."


def text_field(y: int, height: int, text: str, width: int, x: int = 0) -> str:
    return (f"^FO{x},{y}^FB{width},1,0,C^A0N,{height},{height}"
            f"^FH\\^FD{escape(text)}^FS")


def render(inv_no: str, name: str = "", cfg: dict | None = None,
           media: str | None = None, copies: int = 1) -> str:
    """ZPL for one label (printed `copies` times)."""
    cfg = cfg or load_config()
    dpi = cfg["dpi"]
    width = dots(cfg["label_width_mm"], dpi)
    length = dots(cfg["label_height_mm"], dpi)
    media = media or cfg.get("media", "T")
    bar_x = (width - BARCODE_MODULES * MODULE) // 2
    margin = 20

    parts = [
        "^XA",
        "^CI28",
        f"^MT{media}",
        f"^PW{width}",
        f"^LL{length}",
        "^LH0,0",
        text_field(18, 26, cfg.get("owner", ""), width),
        f"^FO{bar_x},52^BY{MODULE}^BCN,{BAR_HEIGHT},N,N,N^FD>:{inv_no}^FS",
        text_field(182, 56, inv_no, width),
    ]
    if name:
        parts.append(text_field(246, 30, fit(name, 30, width - 2 * margin),
                                width - 2 * margin, x=margin))
    parts += [f"^PQ{copies}", "^XZ"]
    return "\n".join(parts) + "\n"


def send(zpl: str, cfg: dict | None = None, timeout: float = 10.0) -> None:
    """Send ZPL to the printer's raw port."""
    cfg = cfg or load_config()
    with socket.create_connection((cfg["printer"], cfg.get("port", 9100)),
                                  timeout=timeout) as sock:
        sock.sendall(zpl.encode("utf-8"))


def preview(zpl: str, out: Path, cfg: dict | None = None) -> Path:
    """Render a PNG preview of the first label via api.labelary.com."""
    cfg = cfg or load_config()
    url = LABELARY.format(dpmm=round(cfg["dpi"] / 25.4),
                          w=cfg["label_width_mm"] / 25.4,
                          h=cfg["label_height_mm"] / 25.4)
    req = urllib.request.Request(url, data=zpl.encode("utf-8"),
                                 headers={"Accept": "image/png"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        out.write_bytes(resp.read())
    return out
