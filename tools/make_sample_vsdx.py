"""Generate docs/sample_investments_flow.vsdx, a small valid Visio file.

Usage: python tools/make_sample_vsdx.py
The file uses only the generic Investments DataFlow example.
"""
import os
import zipfile
from xml.sax.saxutils import escape

OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "sample_investments_flow.vsdx")
NS = "http://schemas.microsoft.com/office/visio/2012/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

# (name, system column x, swimlane)
LANES = ["Front Office", "Data Platform", "Finance & Risk", "External / Client"]
NODES = [
    ("Portfolio Ops", 3.0, "Front Office"),
    ("Order Management", 5.5, "Front Office"),
    ("Investments Warehouse", 8.0, "Data Platform"),
    ("Fund Accounting", 10.5, "Finance & Risk"),
    ("Custodian Bank", 13.0, "External / Client"),
    ("Market Data Feed", 3.0, "Data Platform"),
    ("Risk Analytics", 8.0, "Finance & Risk"),
    ("Compliance Archive", 10.5, "Finance & Risk"),
    ("Investor Portal", 13.0, "External / Client"),
]
EDGES = [
    ("Portfolio Ops", "Order Management", "Book order"),
    ("Order Management", "Investments Warehouse", "Daily pull"),
    ("Investments Warehouse", "Fund Accounting", "Ledger feed"),
    ("Fund Accounting", "Custodian Bank", "Account returned"),
    ("Market Data Feed", "Order Management", "Price feed"),
    ("Market Data Feed", "Risk Analytics", "Market data"),
    ("Order Management", "Risk Analytics", "Positions"),
    ("Investments Warehouse", "Risk Analytics", "Risk snapshot"),
    ("Investments Warehouse", "Compliance Archive", "Archive extract"),
    ("Fund Accounting", "Compliance Archive", "Journal archive"),
    ("Custodian Bank", "Investor Portal", "Account sync"),
    ("Investments Warehouse", "Investor Portal", "Reporting feed"),
]

PAGE_W, LANE_H = 15.0, 1.8
NODE_W, NODE_H = 1.9, 0.7


RECT_GEOM = (
    '<Section N="Geometry" IX="0"><Cell N="NoFill" V="0"/><Cell N="NoLine" V="0"/>'
    '<Row T="RelMoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
    '<Row T="RelLineTo" IX="2"><Cell N="X" V="1"/><Cell N="Y" V="0"/></Row>'
    '<Row T="RelLineTo" IX="3"><Cell N="X" V="1"/><Cell N="Y" V="1"/></Row>'
    '<Row T="RelLineTo" IX="4"><Cell N="X" V="0"/><Cell N="Y" V="1"/></Row>'
    '<Row T="RelLineTo" IX="5"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
    "</Section>"
)
LINE_GEOM = (
    '<Section N="Geometry" IX="0"><Cell N="NoFill" V="1"/><Cell N="NoLine" V="0"/>'
    '<Row T="MoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
    '<Row T="LineTo" IX="2"><Cell N="X" F="Width"/><Cell N="Y" F="Height"/></Row>'
    "</Section>"
)


def lane_center_y(lane):
    # First lane at the top of the page.
    i = LANES.index(lane)
    return 0.5 + (len(LANES) - i) * LANE_H - LANE_H / 2


def cell(n, v):
    return f'<Cell N="{n}" V="{v}"/>'


def build_page():
    shapes, connects = [], []
    sid = 1
    lane_left, lane_w = 0.5, PAGE_W - 1.0
    for lane in LANES:
        cy = lane_center_y(lane)
        shapes.append(
            f'<Shape ID="{sid}" NameU="Swimlane" Type="Shape">'
            + cell("PinX", lane_left + lane_w / 2) + cell("PinY", cy)
            + cell("Width", lane_w) + cell("Height", LANE_H)
            + cell("LocPinX", lane_w / 2) + cell("LocPinY", LANE_H / 2)
            + cell("FillForegnd", "#f2f2f2") + cell("LineColor", "#a0a0a0")
            + RECT_GEOM
            + f"<Text>{escape(lane)}</Text></Shape>"
        )
        sid += 1

    ids = {}
    pos = {}
    slot = {}
    for name, x, lane in NODES:
        cy = lane_center_y(lane)
        # Stack nodes that share a column within the same lane.
        key = (x, lane)
        offset = slot.get(key, 0)
        slot[key] = offset + 1
        if name in ("Risk Analytics", "Compliance Archive"):
            cy -= 0.45
        elif name == "Investor Portal":
            cy += 0.45
        ids[name] = sid
        pos[name] = (x, cy)
        shapes.append(
            f'<Shape ID="{sid}" NameU="Process" Type="Shape">'
            + cell("PinX", x) + cell("PinY", cy) + cell("Width", NODE_W) + cell("Height", NODE_H)
            + cell("LocPinX", NODE_W / 2) + cell("LocPinY", NODE_H / 2)
            + cell("FillForegnd", "#ffffff") + cell("LineColor", "#404040")
            + RECT_GEOM
            + f"<Text>{escape(name)}</Text></Shape>"
        )
        sid += 1

    for src, dst, label in EDGES:
        (x1, y1), (x2, y2) = pos[src], pos[dst]
        shapes.append(
            f'<Shape ID="{sid}" NameU="Dynamic connector" Type="Shape">'
            + cell("BeginX", x1) + cell("BeginY", y1) + cell("EndX", x2) + cell("EndY", y2)
            + cell("PinX", (x1 + x2) / 2) + cell("PinY", (y1 + y2) / 2)
            + cell("Width", x2 - x1) + cell("Height", y2 - y1)
            + cell("LocPinX", (x2 - x1) / 2) + cell("LocPinY", (y2 - y1) / 2)
            + cell("EndArrow", 4) + cell("LineColor", "#404040")
            + LINE_GEOM
            + (f"<Text>{escape(label)}</Text>" if label else "")
            + "</Shape>"
        )
        connects.append(f'<Connect FromSheet="{sid}" FromCell="BeginX" FromPart="9" ToSheet="{ids[src]}" ToCell="PinX" ToPart="3"/>')
        connects.append(f'<Connect FromSheet="{sid}" FromCell="EndX" FromPart="12" ToSheet="{ids[dst]}" ToCell="PinX" ToPart="3"/>')
        sid += 1

    page_h = 1.0 + len(LANES) * LANE_H
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<PageContents xmlns="{NS}" xmlns:r="{RNS}" xml:space="preserve">'
        "<Shapes>" + "".join(shapes) + "</Shapes>"
        "<Connects>" + "".join(connects) + "</Connects>"
        "</PageContents>"
    ), page_h


def main():
    page, page_h = build_page()
    files = {
        "[Content_Types].xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/>'
            '<Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/>'
            '<Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/>'
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            "</Types>",
        "_rels/.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            "</Relationships>",
        "docProps/app.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            "<Application>DataFlow sample generator</Application></Properties>",
        "docProps/core.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Investments DataFlow sample</dc:title></cp:coreProperties>',
        "visio/document.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<VisioDocument xmlns="{NS}" xmlns:r="{RNS}" xml:space="preserve">'
            '<DocumentSettings/><Colors/><FaceNames/><StyleSheets/></VisioDocument>',
        "visio/_rels/document.xml.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/pages" Target="pages/pages.xml"/>'
            "</Relationships>",
        "visio/pages/pages.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<Pages xmlns="{NS}" xmlns:r="{RNS}" xml:space="preserve">'
            f'<Page ID="0" NameU="Investments DataFlow" Name="Investments DataFlow"><PageSheet>'
            f'<Cell N="PageWidth" V="{PAGE_W}"/><Cell N="PageHeight" V="{page_h}"/></PageSheet>'
            '<Rel r:id="rId1"/></Page></Pages>',
        "visio/pages/_rels/pages.xml.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/page" Target="page1.xml"/>'
            "</Relationships>",
        "visio/pages/page1.xml": page,
    }
    out = os.path.abspath(OUT)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    print("wrote", out)


if __name__ == "__main__":
    main()
