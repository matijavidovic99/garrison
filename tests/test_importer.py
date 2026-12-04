import io

from openpyxl import Workbook

from garrison import importer


def test_csv_template_roundtrip():
    rows = importer.read_rows("t.csv", importer.template_csv().encode())
    assert len(rows) == 2
    assert rows[0]["tiv"] == 25_000_000 and rows[1]["tiv"] == 40_000_000
    assert rows[1]["lat"] == 37.942 and rows[0]["near_sensitive"] == 1
    assert rows[1]["asset_type"] == "industrial or logistics"


def test_xlsx_with_broker_headers():
    wb = Workbook()
    ws = wb.active
    ws.append(["Location ID", "Site Address", "Country", "Occupancy", "TIV", "Employees"])
    ws.append(["L1", "Ermou 10, Athens", "Greece", "Shop", "€6,000,000", 25])
    buf = io.BytesIO()
    wb.save(buf)
    rows = importer.read_rows("s.xlsx", buf.getvalue())
    assert rows[0]["ref"] == "L1" and rows[0]["asset_type"] == "retail"
    assert rows[0]["tiv"] == 6_000_000 and rows[0]["headcount"] == 25


def test_rejects_file_without_location():
    import pytest
    with pytest.raises(ValueError):
        importer.read_rows("x.csv", b"name,value\na,1\n")
