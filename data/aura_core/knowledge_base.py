from __future__ import annotations
import csv
from datetime import datetime
from html import unescape
import io
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import zipfile

log = logging.getLogger(__name__)

_TEXT_EXTS = frozenset({
    ".txt", ".md", ".markdown", ".json", ".py", ".js", ".ts",
    ".jsx", ".tsx", ".css", ".sql", ".log", ".yaml", ".yml",
    ".xml", ".sh", ".ini", ".toml", ".env",
})
_CSV_EXTS = frozenset({".csv", ".tsv"})
_EXCEL_EXTS = frozenset({".xlsx", ".xlsm", ".xltx"})
_SLIDE_EXTS = frozenset({".pptx", ".pptm", ".potx"})
_DOCX_EXTS = frozenset({".docx"})
_RICH_TEXTUTIL_EXTS = frozenset({".doc", ".rtf", ".rtfd", ".odt"})
_HTML_EXTS = frozenset({".html", ".htm"})
_IMAGE_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif",
    ".bmp", ".tiff", ".tif", ".gif",
})
_UNSUPPORTED_BINARY_EXTS = frozenset({
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma",
    ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".exe", ".dll", ".so", ".dylib", ".bin",
    ".zip", ".tar", ".gz", ".rar", ".7z", ".dmg", ".iso",
})
_FTS_RESERVED = frozenset({"and", "or", "not", "near"})
_MAX_CHARS_PER_DOC = 280_000
_CHUNK_TARGET = 720
_CHUNK_OVERLAP = 100

_OCR_BIN = Path(__file__).resolve().parent.parent / "bin" / "aura-ocr"

_JXA_PDF_SCRIPT = r"""
ObjC.import("PDFKit");
function run(argv) {
  if (!argv || !argv.length) return "";
  var url = $.NSURL.fileURLWithPath(argv[0]);
  var doc = $.PDFDocument.alloc.initWithURL(url);
  if (!doc) return "";
  var count = doc.pageCount;
  var out = ["Total Pages: " + count];
  for (var i = 0; i < count; i++) {
    var page = doc.pageAtIndex(i);
    if (page) {
      var s = page.string;
      var txt = s ? ObjC.unwrap(s).trim() : "";
      if (txt) out.push("[Page " + (i + 1) + "/" + count + "]\n" + txt);
    }
  }
  return out.join("\n\n");
}
"""

_JXA_PDF_RENDER_SCRIPT = r"""
ObjC.import("PDFKit");
ObjC.import("AppKit");
function run(argv) {
  if (!argv || argv.length < 2) return "0";
  var url = $.NSURL.fileURLWithPath(argv[0]);
  var outDir = argv[1];
  var maxPages = argv.length > 2 ? parseInt(argv[2], 10) : 12;
  var doc = $.PDFDocument.alloc.initWithURL(url);
  if (!doc) return "0";
  var count = Math.min(doc.pageCount, maxPages);
  for (var i = 0; i < count; i++) {
    var page = doc.pageAtIndex(i);
    if (!page) continue;
    var bounds = page.boundsForBox($.kPDFDisplayBoxMediaBox);
    var scale = 2.0;
    var w = Math.max(100, bounds.size.width * scale);
    var h = Math.max(100, bounds.size.height * scale);
    var img = page.thumbnailOfSizeForBox($.NSMakeSize(w, h), $.kPDFDisplayBoxMediaBox);
    if (!img) continue;
    var tiff = img.TIFFRepresentation;
    var rep = $.NSBitmapImageRep.imageRepWithData(tiff);
    var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));
    var outPath = outDir + "/page_" + (i + 1) + ".png";
    png.writeToFileAtomically(outPath, true);
  }
  return String(doc.pageCount);
}
"""


class KnowledgeBase:
    """100% offline SQLite FTS5 Second Brain & Viva Quizzer for PDFs, Images (OCR), Office Docs, and Code."""

    def __init__(self, db, ocr_bin: Path | None = None):
        self.db = db
        self.ocr_bin = Path(ocr_bin) if ocr_bin else _OCR_BIN

    @staticmethod
    def _format_size(num_bytes: int) -> str:
        if num_bytes < 1024:
            return f"{num_bytes} B"
        if num_bytes < 1024 * 1024:
            return f"{num_bytes / 1024:.1f} KB"
        return f"{num_bytes / (1024 * 1024):.2f} MB"

    def _run_vision_on_path(self, img_path: Path) -> tuple[str, list[str]]:
        """Run offline Apple Vision OCR + object/scene classification on an image."""
        if self.ocr_bin.is_file():
            try:
                proc = subprocess.run(
                    [str(self.ocr_bin), str(img_path), "--classify"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    import json as _json

                    data = _json.loads(proc.stdout.strip())
                    return str(data.get("ocr") or "").strip(), list(data.get("labels") or [])
            except Exception as exc:
                log.warning("aura-ocr --classify failed on %s: %s", img_path.name, exc)
        return self._run_ocr_on_path(img_path), []

    @staticmethod
    def _dominant_colors(im) -> list[str]:
        """Extract top 3 human-readable dominant colors from a PIL Image."""
        try:
            small = im.convert("RGB").resize((32, 32))
            pal = small.quantize(colors=4).convert("RGB")
            counts = sorted(pal.getcolors(maxcolors=16) or [], reverse=True)
            names: list[str] = []
            for _, (r, g, b) in counts[:4]:
                if max(r, g, b) < 48:
                    c = "black"
                elif min(r, g, b) > 210:
                    c = "white"
                elif max(r, g, b) - min(r, g, b) < 28:
                    c = "gray"
                elif r > 170 and g > 70 and b < 75 and r > g:
                    c = "orange"
                elif r > 150 and g < 80 and b < 80:
                    c = "red"
                elif r > 180 and g > 160 and b < 90:
                    c = "yellow"
                elif g > r and g > b:
                    c = "green"
                elif b > r and b > g:
                    c = "blue"
                elif r > g > b:
                    c = "brown"
                else:
                    c = "neutral"
                if c not in names:
                    names.append(c)
            return names[:3]
        except Exception:
            return []

    def _run_ocr_on_path(self, img_path: Path) -> str:
        """Run offline Apple Vision OCR on an image file."""
        if self.ocr_bin.is_file():
            try:
                proc = subprocess.run(
                    [str(self.ocr_bin), str(img_path)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout.strip()
            except Exception as exc:
                log.warning("aura-ocr failed on %s: %s", img_path.name, exc)

        # Fallback: inline swift Vision OCR if binary is missing
        swift_code = (
            'import Foundation\nimport Vision\nimport AppKit\n'
            'let p = CommandLine.arguments[1]\n'
            'guard let img = NSImage(contentsOfFile: p), '
            'let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(1) }\n'
            'let req = VNRecognizeTextRequest()\n'
            'req.recognitionLevel = .accurate\nreq.usesLanguageCorrection = true\n'
            'try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])\n'
            'let out = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }\n'
            'print(out.joined(separator: "\\n"))'
        )
        try:
            proc = subprocess.run(
                ["swift", "-e", swift_code, str(img_path)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return proc.stdout.strip() if proc.returncode == 0 else ""
        except Exception as exc:
            log.warning("Swift Vision OCR fallback failed: %s", exc)
            return ""

    def _extract_pdf_text(self, filename: str, raw_bytes: bytes) -> str:
        page_count = 0
        meta_parts: list[str] = []
        pages_text: list[str] = []

        # 1. Primary: pypdf (fast, exact page count & metadata, zero subprocess overhead)
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            page_count = len(reader.pages)
            meta = reader.metadata
            if meta:
                if getattr(meta, "title", None):
                    meta_parts.append(f"Title: {str(meta.title).strip()}")
                if getattr(meta, "author", None):
                    meta_parts.append(f"Author: {str(meta.author).strip()}")

            for idx, page in enumerate(reader.pages, start=1):
                try:
                    txt = (page.extract_text() or "").replace("\ufffc", " ").strip()
                except Exception:
                    txt = ""
                if txt:
                    pages_text.append(f"[Page {idx}/{page_count}]\n{txt}")
        except Exception as exc:
            log.warning("pypdf extraction failed for %s: %s", filename, exc)

        if pages_text:
            header = f"Document: {filename} | Type: PDF | Total Pages: {page_count} | Size: {self._format_size(len(raw_bytes))}"
            if meta_parts:
                header += " | " + " | ".join(meta_parts)
            return header + "\n\n" + "\n\n".join(pages_text)

        # 2. Fallback: macOS PDFKit via osascript
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = Path(tf.name)
            proc = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", _JXA_PDF_SCRIPT, str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=35,
                check=False,
            )
            jxa_out = proc.stdout.replace("\ufffc", " ").strip() if proc.returncode == 0 else ""
            if jxa_out and "[Page " in jxa_out:
                return f"Document: {filename} | Type: PDF | Size: {self._format_size(len(raw_bytes))}\n{jxa_out}"

            # 3. Fallback for scanned / image-only PDFs: render pages and run Apple Vision OCR
            with tempfile.TemporaryDirectory() as tmp_dir:
                rproc = subprocess.run(
                    ["osascript", "-l", "JavaScript", "-e", _JXA_PDF_RENDER_SCRIPT, str(tmp_path), tmp_dir, "12"],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    check=False,
                )
                total_pages = int(rproc.stdout.strip()) if rproc.returncode == 0 and rproc.stdout.strip().isdigit() else page_count
                ocr_pages: list[str] = []
                for png_file in sorted(Path(tmp_dir).glob("page_*.png"), key=lambda p: int(p.stem.split("_")[1])):
                    pnum = png_file.stem.split("_")[1]
                    ocr_txt = self._run_ocr_on_path(png_file)
                    if ocr_txt:
                        label = f"{pnum}/{total_pages}" if total_pages else pnum
                        ocr_pages.append(f"[Page {label} (OCR)]\n{ocr_txt}")
                if ocr_pages:
                    hdr = f"Document: {filename} | Type: Scanned PDF (OCR) | Total Pages: {total_pages or len(ocr_pages)} | Size: {self._format_size(len(raw_bytes))}"
                    return hdr + "\n\n" + "\n\n".join(ocr_pages)
        except Exception as exc:
            log.warning("PDFKit/OCR extraction failed for %s: %s", filename, exc)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

        if page_count > 0:
            return (
                f"Document: {filename} | Type: PDF | Total Pages: {page_count} | Size: {self._format_size(len(raw_bytes))}\n\n"
                "Note: This PDF contains no extractable text or recognizable OCR text."
            )
        return ""

    def _extract_image_text(self, filename: str, raw_bytes: bytes, ext: str) -> str:
        dims = ""
        fmt = ext.lstrip(".").upper()
        colors: list[str] = []
        try:
            from PIL import Image

            with Image.open(io.BytesIO(raw_bytes)) as im:
                dims = f"{im.width}x{im.height}"
                fmt = im.format or fmt
                colors = self._dominant_colors(im)
        except Exception:
            pass

        tmp_path: Path | None = None
        ocr_text = ""
        labels: list[str] = []
        try:
            with tempfile.NamedTemporaryFile(suffix=ext or ".png", delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = Path(tf.name)
            ocr_text, labels = self._run_vision_on_path(tmp_path)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

        header_parts = [f"Image: {filename}", f"Format: {fmt}"]
        if dims:
            header_parts.append(f"Resolution: {dims}")
        header_parts.append(f"Size: {self._format_size(len(raw_bytes))}")
        header = " | ".join(header_parts)

        sections: list[str] = [header]
        if labels:
            sections.append("[Apple Vision Detected Labels]\n" + ", ".join(labels))
        if colors:
            sections.append("[Dominant Colors]\n" + ", ".join(colors))
        if ocr_text:
            sections.append("[Extracted Text (OCR)]\n" + ocr_text)
        else:
            sections.append(
                "[Note]\nThis is a photo/visual image with no readable text detected by OCR. "
                "AURA uses a local text-only LLM + offline Apple Vision classifier (labels & colors above) rather than a multimodal vision-language model."
            )
        return "\n\n".join(sections)

    def _extract_docx_text(self, filename: str, raw_bytes: bytes) -> str:
        try:
            from docx import Document

            doc = Document(io.BytesIO(raw_bytes))
            parts: list[str] = []
            for p in doc.paragraphs:
                txt = p.text.strip()
                if txt:
                    parts.append(txt)
            for t_idx, table in enumerate(doc.tables, start=1):
                rows_out = []
                for row in table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        rows_out.append(" | ".join(cells))
                if rows_out:
                    parts.append(f"[Table {t_idx}]\n" + "\n".join(rows_out))
            header = f"Document: {filename} | Type: Word (DOCX) | Paragraphs: {len(doc.paragraphs)} | Tables: {len(doc.tables)} | Size: {self._format_size(len(raw_bytes))}"
            return header + "\n\n" + "\n\n".join(parts)
        except Exception as exc:
            log.warning("python-docx failed for %s, falling back to textutil: %s", filename, exc)
            txt = self._extract_textutil(raw_bytes, ".docx")
            if txt:
                return f"Document: {filename} | Type: Word (DOCX) | Size: {self._format_size(len(raw_bytes))}\n\n{txt}"
            return ""

    def _extract_excel_text(self, filename: str, raw_bytes: bytes) -> str:
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            sheet_names = wb.sheetnames
            sections: list[str] = []
            for sname in sheet_names:
                ws = wb[sname]
                row_lines: list[str] = []
                row_count = 0
                for row in ws.iter_rows(values_only=True):
                    vals = ["" if v is None else str(v).strip() for v in row]
                    if not any(vals):
                        continue
                    row_count += 1
                    if row_count <= 250:
                        # Trim trailing empty cells
                        while vals and vals[-1] == "":
                            vals.pop()
                        row_lines.append(" | ".join(vals))
                if row_lines:
                    extra = f" (showing first 250 of {row_count} non-empty rows)" if row_count > 250 else f" ({row_count} rows)"
                    sections.append(f"[Sheet: {sname}{extra}]\n" + "\n".join(row_lines))
                else:
                    sections.append(f"[Sheet: {sname} (empty)]")
            wb.close()
            header = (
                f"Spreadsheet: {filename} | Type: Excel | Total Sheets: {len(sheet_names)} "
                f"({', '.join(sheet_names)}) | Size: {self._format_size(len(raw_bytes))}"
            )
            return header + "\n\n" + "\n\n".join(sections)
        except ImportError:
            return self._extract_excel_xml_fallback(filename, raw_bytes)
        except Exception as exc:
            log.warning("openpyxl failed for %s: %s", filename, exc)
            return self._extract_excel_xml_fallback(filename, raw_bytes)

    def _extract_excel_xml_fallback(self, filename: str, raw_bytes: bytes) -> str:
        """Pure-stdlib ZIP/XML XLSX reader so Excel extraction works on fresh Macs with zero pip packages."""
        try:
            import xml.etree.ElementTree as ET

            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                shared: list[str] = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in sst.findall(".//s:si", ns):
                        shared.append("".join(t.text or "" for t in si.findall(".//s:t", ns)))

                sheet_names: list[str] = []
                if "xl/workbook.xml" in zf.namelist():
                    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                    sheet_names = [el.attrib.get("name", f"Sheet{i+1}") for i, el in enumerate(wb_root.findall(".//s:sheet", ns))]

                sheet_files = sorted(
                    n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)
                )
                if not sheet_names or len(sheet_names) != len(sheet_files):
                    sheet_names = [f"Sheet {i+1}" for i in range(len(sheet_files))]

                sections: list[str] = []
                for idx, sf in enumerate(sheet_files):
                    sname = sheet_names[idx]
                    root = ET.fromstring(zf.read(sf))
                    row_lines: list[str] = []
                    row_count = 0
                    for row_el in root.findall(".//s:row", ns):
                        vals: list[str] = []
                        for cell in row_el.findall("s:c", ns):
                            ctype = cell.attrib.get("t", "")
                            if ctype == "inlineStr":
                                txt = "".join(t.text or "" for t in cell.findall(".//s:t", ns)).strip()
                            else:
                                v_el = cell.find("s:v", ns)
                                raw_v = (v_el.text or "").strip() if v_el is not None else ""
                                if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                                    txt = shared[int(raw_v)].strip()
                                else:
                                    txt = raw_v
                            vals.append(txt)
                        if not any(vals):
                            continue
                        row_count += 1
                        if row_count <= 250:
                            while vals and vals[-1] == "":
                                vals.pop()
                            row_lines.append(" | ".join(vals))
                    if row_lines:
                        extra = f" (showing first 250 of {row_count} non-empty rows)" if row_count > 250 else f" ({row_count} rows)"
                        sections.append(f"[Sheet: {sname}{extra}]\n" + "\n".join(row_lines))
                    else:
                        sections.append(f"[Sheet: {sname} (empty)]")

                if not sections:
                    return ""
                header = (
                    f"Spreadsheet: {filename} | Type: Excel | Total Sheets: {len(sheet_names)} "
                    f"({', '.join(sheet_names)}) | Size: {self._format_size(len(raw_bytes))}"
                )
                return header + "\n\n" + "\n\n".join(sections)
        except Exception as exc:
            log.warning("Stdlib XLSX XML fallback failed for %s: %s", filename, exc)
            return ""

    def _extract_csv_text(self, filename: str, raw_bytes: bytes, ext: str) -> str:
        decoded = raw_bytes.decode("utf-8", errors="ignore")
        delim = "\t" if ext == ".tsv" else ","
        rows_out: list[str] = []
        total_rows = 0
        col_count = 0
        try:
            reader = csv.reader(io.StringIO(decoded), delimiter=delim)
            for row in reader:
                if not any(c.strip() for c in row):
                    continue
                total_rows += 1
                col_count = max(col_count, len(row))
                if total_rows <= 300:
                    rows_out.append(" | ".join(c.strip() for c in row))
        except Exception:
            rows_out = decoded.splitlines()[:300]
            total_rows = len(decoded.splitlines())

        header = f"Spreadsheet: {filename} | Type: {ext.lstrip('.').upper()} | Rows: {total_rows} | Columns: {col_count} | Size: {self._format_size(len(raw_bytes))}"
        return header + "\n\n" + "\n".join(rows_out)

    def _extract_pptx_text(self, filename: str, raw_bytes: bytes) -> str:
        try:
            from pptx import Presentation

            prs = Presentation(io.BytesIO(raw_bytes))
            total_slides = len(prs.slides)
            slide_blocks: list[str] = []
            for idx, slide in enumerate(prs.slides, start=1):
                lines: list[str] = []
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        for para in shape.text_frame.paragraphs:
                            t = para.text.strip()
                            if t:
                                lines.append(t)
                    if shape.has_table:
                        for row in shape.table.rows:
                            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                            if any(cells):
                                lines.append(" | ".join(cells))
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                    notes = slide.notes_slide.notes_text_frame.text.strip()
                    if notes:
                        lines.append(f"[Speaker Notes]: {notes}")
                body = "\n".join(lines) if lines else "(No text on slide)"
                slide_blocks.append(f"[Slide {idx}/{total_slides}]\n{body}")

            header = f"Presentation: {filename} | Type: PowerPoint (PPTX) | Total Slides: {total_slides} | Size: {self._format_size(len(raw_bytes))}"
            return header + "\n\n" + "\n\n".join(slide_blocks)
        except Exception as exc:
            log.warning("python-pptx failed for %s: %s", filename, exc)
            # Fallback: extract XML text from ppt/slides/slide*.xml inside zip
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    slide_files = sorted(
                        n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)
                    )
                    blocks = []
                    for i, sf in enumerate(slide_files, start=1):
                        xml_str = zf.read(sf).decode("utf-8", errors="ignore")
                        texts = [unescape(m) for m in re.findall(r"<a:t[^>]*>(.*?)</a:t>", xml_str)]
                        if texts:
                            blocks.append(f"[Slide {i}/{len(slide_files)}]\n" + " ".join(texts))
                    if blocks:
                        return f"Presentation: {filename} | Total Slides: {len(slide_files)}\n\n" + "\n\n".join(blocks)
            except Exception:
                pass
            return ""

    def _extract_textutil(self, raw_bytes: bytes, suffix: str) -> str:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = Path(tf.name)
            proc = subprocess.run(
                ["textutil", "-convert", "txt", "-stdout", str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            return proc.stdout if proc.returncode == 0 else ""
        except Exception as exc:
            log.warning("textutil extraction failed: %s", exc)
            return ""
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    def extract_text(self, filename: str, raw_bytes: bytes) -> str:
        ext = Path(filename).suffix.lower()
        if ext in _UNSUPPORTED_BINARY_EXTS:
            return ""
        text = ""
        if ext == ".pdf":
            text = self._extract_pdf_text(filename, raw_bytes)
        elif ext in _IMAGE_EXTS:
            text = self._extract_image_text(filename, raw_bytes, ext)
        elif ext in _DOCX_EXTS:
            text = self._extract_docx_text(filename, raw_bytes)
        elif ext in _EXCEL_EXTS:
            text = self._extract_excel_text(filename, raw_bytes)
        elif ext in _CSV_EXTS:
            text = self._extract_csv_text(filename, raw_bytes, ext)
        elif ext in _SLIDE_EXTS:
            text = self._extract_pptx_text(filename, raw_bytes)
        elif ext in _RICH_TEXTUTIL_EXTS:
            raw_txt = self._extract_textutil(raw_bytes, ext)
            if raw_txt and raw_txt.strip():
                text = f"Document: {filename} | Type: {ext.lstrip('.').upper()} | Size: {self._format_size(len(raw_bytes))}\n\n{raw_txt}"
        elif ext in _HTML_EXTS:
            decoded = raw_bytes.decode("utf-8", errors="ignore")
            decoded = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", decoded, flags=re.IGNORECASE | re.DOTALL)
            clean_html = unescape(re.sub(r"<[^>]+>", " ", decoded)).strip()
            if clean_html:
                text = f"Document: {filename} | Type: HTML | Size: {self._format_size(len(raw_bytes))}\n\n{clean_html}"
        elif ext in _TEXT_EXTS or not ext:
            decoded = raw_bytes.decode("utf-8", errors="ignore").strip()
            if decoded:
                text = f"File: {filename} | Type: {ext.lstrip('.').upper() or 'TEXT'} | Size: {self._format_size(len(raw_bytes))}\n\n{decoded}"
        else:
            # Reject likely binary payloads with high NUL / non-printable byte ratios
            sample = raw_bytes[:2048]
            if b"\x00" in sample:
                return ""
            decoded = raw_bytes.decode("utf-8", errors="ignore").strip()
            if decoded:
                text = f"File: {filename} | Size: {self._format_size(len(raw_bytes))}\n\n{decoded}"

        text = re.sub(r"\r\n?", "\n", text)
        text = re.sub(r"[ \t\f\v]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(text) > _MAX_CHARS_PER_DOC:
            text = text[:_MAX_CHARS_PER_DOC]
        return text

    @staticmethod
    def _chunk_text(text: str) -> list[str]:
        if not text:
            return []
        chunks: list[str] = []
        n = len(text)
        start = 0
        while start < n and len(chunks) < 400:
            end = min(n, start + _CHUNK_TARGET)
            if end < n:
                cut = text.rfind("\n", start + _CHUNK_TARGET // 2, end)
                if cut == -1:
                    cut = text.rfind(". ", start + _CHUNK_TARGET // 2, end)
                if cut == -1:
                    cut = text.rfind(" ", start + _CHUNK_TARGET // 2, end)
                if cut > start:
                    end = cut + 1
            piece = text[start:end].strip()
            if piece:
                chunks.append(piece)
            if end >= n:
                break
            next_start = max(start + 1, end - _CHUNK_OVERLAP)
            while next_start < n and next_start > 0 and not text[next_start - 1].isspace():
                next_start += 1
            start = next_start
        return chunks

    def ingest_file(self, filename: str, raw_bytes: bytes) -> dict:
        clean_name = Path(filename or "notes.txt").name
        ext = Path(clean_name).suffix.lower() or ".txt"
        if ext in _UNSUPPORTED_BINARY_EXTS:
            return {
                "success": False,
                "message": (
                    f"'{clean_name}' ({ext}) is not supported. Audio, video, archive, and binary files cannot be indexed. "
                    "Supported formats: PDF, PNG/JPG/JPEG/WEBP/HEIC, DOCX/DOC/RTF, XLSX/CSV, PPTX, TXT/MD/Code."
                ),
                "documents": self.list_documents(),
            }
        extracted = self.extract_text(clean_name, raw_bytes)
        if not extracted or len(extracted) < 10:
            return {
                "success": False,
                "message": (
                    f"Could not extract readable content from '{clean_name}' (empty or unsupported file). "
                    "Supported formats: PDF, PNG/JPG/JPEG/WEBP/HEIC, DOCX/DOC/RTF, XLSX/CSV, PPTX, TXT/MD/Code."
                ),
                "documents": self.list_documents(),
            }

        chunks = self._chunk_text(extracted)
        if not chunks:
            return {
                "success": False,
                "message": f"No searchable content found inside '{clean_name}'.",
                "documents": self.list_documents(),
            }

        now_iso = datetime.now().isoformat()
        with self.db.connect() as conn:
            old_rows = conn.execute("SELECT id FROM notes_documents WHERE filename = ?", (clean_name,)).fetchall()
            for r in old_rows:
                conn.execute("DELETE FROM notes_chunks_fts WHERE doc_id = ?", (r["id"],))
                conn.execute("DELETE FROM notes_documents WHERE id = ?", (r["id"],))

            cur = conn.execute(
                """
                INSERT INTO notes_documents (filename, file_ext, size_bytes, char_count, chunk_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (clean_name, ext, len(raw_bytes), len(extracted), len(chunks), now_iso),
            )
            doc_id = cur.lastrowid
            conn.executemany(
                "INSERT INTO notes_chunks_fts (doc_id, chunk_index, filename, content) VALUES (?, ?, ?, ?)",
                [(doc_id, idx, clean_name, ch) for idx, ch in enumerate(chunks)],
            )

        return {
            "success": True,
            "message": f"Indexed '{clean_name}' ({len(chunks)} chunks, {len(extracted):,} chars) locally into SQLite FTS5.",
            "document": {
                "id": doc_id,
                "filename": clean_name,
                "file_ext": ext,
                "size_bytes": len(raw_bytes),
                "char_count": len(extracted),
                "chunk_count": len(chunks),
                "created_at": now_iso,
            },
            "preview": chunks[0][:260],
            "documents": self.list_documents(),
        }

    def list_documents(self) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, filename, file_ext, size_bytes, char_count, chunk_count, created_at FROM notes_documents ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_document(self, doc_id: int) -> dict:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM notes_chunks_fts WHERE doc_id = ?", (int(doc_id),))
            conn.execute("DELETE FROM notes_documents WHERE id = ?", (int(doc_id),))
        return {"success": True, "documents": self.list_documents()}

    def clear_documents(self) -> dict:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM notes_chunks_fts")
            conn.execute("DELETE FROM notes_documents")
        return {"success": True, "documents": []}

    def _sample_spread_chunks(self, limit: int = 6, doc_id: int | None = None) -> list[dict]:
        """Sample chunks evenly across the whole document(s) so summaries cover beginning, middle, and end."""
        with self.db.connect() as conn:
            if doc_id is not None:
                all_rows = conn.execute(
                    "SELECT doc_id, chunk_index, filename, content FROM notes_chunks_fts WHERE doc_id = ? ORDER BY chunk_index ASC",
                    (int(doc_id),),
                ).fetchall()
            else:
                all_rows = conn.execute(
                    "SELECT doc_id, chunk_index, filename, content FROM notes_chunks_fts ORDER BY doc_id DESC, chunk_index ASC"
                ).fetchall()

        if not all_rows:
            return []
        if len(all_rows) <= limit:
            return [dict(r) for r in all_rows]

        indices = sorted({round(i * (len(all_rows) - 1) / (limit - 1)) for i in range(limit)})
        return [dict(all_rows[idx]) for idx in indices]

    def search_chunks(self, query: str, limit: int = 5, doc_id: int | None = None) -> list[dict]:
        tokens = [
            t.lower()
            for t in re.findall(r"[A-Za-z0-9]{2,}", query or "")
            if t.lower() not in _FTS_RESERVED
        ]
        stop = {
            "what", "when", "where", "which", "who", "why", "how", "from", "notes", "note",
            "pdf", "doc", "docs", "file", "about", "explain", "tell", "give", "summarize",
            "summary", "quiz", "viva", "questions", "ask", "this", "that", "there", "many",
            "these", "those", "document", "image", "sheet", "excel", "slide", "slides",
        }
        topic_tokens = [t for t in tokens if t not in stop] or tokens

        rows: list[dict] = []
        with self.db.connect() as conn:
            if topic_tokens:
                fts_query = " OR ".join(f'"{t}"*' for t in topic_tokens[:8])
                try:
                    if doc_id is not None:
                        fetched = conn.execute(
                            """
                            SELECT doc_id, chunk_index, filename, content
                            FROM notes_chunks_fts
                            WHERE notes_chunks_fts MATCH ? AND doc_id = ?
                            ORDER BY bm25(notes_chunks_fts)
                            LIMIT ?
                            """,
                            (fts_query, int(doc_id), limit),
                        ).fetchall()
                    else:
                        fetched = conn.execute(
                            """
                            SELECT doc_id, chunk_index, filename, content
                            FROM notes_chunks_fts
                            WHERE notes_chunks_fts MATCH ?
                            ORDER BY bm25(notes_chunks_fts)
                            LIMIT ?
                            """,
                            (fts_query, limit),
                        ).fetchall()
                    rows = [dict(r) for r in fetched]
                except sqlite3.OperationalError:
                    rows = []

            # Always ensure chunk 0 (which holds metadata like Total Pages/Slides/Sheets/Resolution) is included
            if doc_id is not None:
                meta_rows = conn.execute(
                    "SELECT doc_id, chunk_index, filename, content FROM notes_chunks_fts WHERE doc_id = ? AND chunk_index = 0",
                    (int(doc_id),),
                ).fetchall()
            else:
                meta_rows = conn.execute(
                    "SELECT doc_id, chunk_index, filename, content FROM notes_chunks_fts WHERE chunk_index = 0 ORDER BY doc_id DESC LIMIT 10"
                ).fetchall()

        seen = {(r["doc_id"], r["chunk_index"]) for r in rows}
        combined: list[dict] = []
        for mr in meta_rows:
            d = dict(mr)
            if (d["doc_id"], d["chunk_index"]) not in seen:
                combined.append(d)
                seen.add((d["doc_id"], d["chunk_index"]))
        combined.extend(rows)

        if not combined:
            return self._sample_spread_chunks(limit=limit, doc_id=doc_id)
        return combined[: max(limit, len(meta_rows) + 4)]

    def _run_llm(self, llm_engine, system_prompt: str, user_prompt: str, max_tokens: int | None = None) -> str | None:
        if llm_engine is None:
            return None
        try:
            is_ready = getattr(llm_engine, "_is_ready", False) or (
                hasattr(llm_engine, "is_healthy") and llm_engine.is_healthy()
            )
            if not is_ready and hasattr(llm_engine, "start"):
                is_ready = bool(llm_engine.start())
            if not is_ready or not hasattr(llm_engine, "_post_chat"):
                return None
            payload = {
                "model": "local-embedded",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": max_tokens if (max_tokens is not None and max_tokens > 0) else -1,
            }
            return llm_engine._post_chat(payload, timeout=60.0)
        except Exception as exc:
            log.debug("Notes LLM synthesis failed: %s", exc)
            return None

    @staticmethod
    def _build_context(chunks: list[dict], max_total_chars: int = 3400) -> tuple[str, list[str]]:
        parts: list[str] = []
        sources: list[str] = []
        used = 0
        for ch in chunks:
            fname = ch["filename"]
            if fname not in sources:
                sources.append(fname)
            snippet = ch["content"].strip()
            room = max_total_chars - used
            if room <= 120:
                break
            if len(snippet) > room:
                snippet = snippet[:room] + "..."
            parts.append(f"[{fname} §{ch['chunk_index'] + 1}]\n{snippet}")
            used += len(snippet)
        return "\n\n".join(parts), sources

    def answer_query(self, query: str, llm_engine, doc_id: int | None = None) -> dict:
        docs = self.list_documents()
        if not docs:
            return {
                "success": False,
                "mode": "qa",
                "sources": [],
                "message": "No files are indexed yet. Click the Add Files button beside Dark Mode to attach a PDF, Image, Word, Excel, PowerPoint, or text file.",
            }

        chunks = self.search_chunks(query, limit=5, doc_id=doc_id)
        ctx, sources = self._build_context(chunks, max_total_chars=6000)
        sys_prompt = (
            "You are AURA's offline document assistant.\n"
            "Answer strictly using the exact facts, names, model IDs, and numbers in the attached file context below.\n"
            "Quote key identifiers verbatim and NEVER invent details not written in the text. If missing, state what is missing.\n\n"
            f"Document Context:\n{ctx}"
        )
        reply = self._run_llm(llm_engine, sys_prompt, query)
        if not reply:
            excerpts = "\n\n".join(f"• ({c['filename']}): {c['content'][:280].strip()}..." for c in chunks[:2])
            reply = f"Matched excerpts from {', '.join(sources)}:\n{excerpts}"
        return {"success": True, "mode": "qa", "sources": sources, "message": reply}

    def summarize_notes(self, llm_engine, doc_id: int | None = None) -> dict:
        docs = self.list_documents()
        if not docs:
            return {
                "success": False,
                "mode": "summary",
                "sources": [],
                "message": "No files are indexed yet. Attach a PDF, Image, Word, Excel, PowerPoint, or text file first.",
            }

        chunks = self._sample_spread_chunks(limit=6, doc_id=doc_id)
        ctx, sources = self._build_context(chunks, max_total_chars=6000)
        sys_prompt = (
            "You are AURA's offline document assistant.\n"
            "Write a factual summary strictly from the Document Content below. Do NOT invent exams, courses, or details not in the file.\n"
            "Start with a 1-line overview stating the filename and topic (only quote exact page, slide, or sheet counts if explicitly written in the header), "
            "then give 3-5 concise bullet points covering only the stated facts.\n\n"
            f"Document Content:\n{ctx}"
        )
        reply = self._run_llm(llm_engine, sys_prompt, "Summarize this document cleanly using only facts stated in the text.")
        if not reply:
            reply = f"Summary highlights from {', '.join(sources)}:\n" + "\n".join(
                f"• {c['content'][:240].strip()}..." for c in chunks[:4]
            )
        return {"success": True, "mode": "summary", "sources": sources, "message": reply}

    def generate_viva_quiz(self, llm_engine, count: int = 5, doc_id: int | None = None, topic: str = "") -> dict:
        docs = self.list_documents()
        if not docs:
            return {
                "success": False,
                "mode": "quiz",
                "sources": [],
                "message": "No files are indexed yet. Attach study notes, slides, or a PDF first to generate viva questions.",
            }

        chunks = self.search_chunks(topic or "", limit=max(5, count), doc_id=doc_id)
        ctx, sources = self._build_context(chunks, max_total_chars=5000)
        sys_prompt = (
            f"You are an oral-exam / viva mentor for AURA.\n"
            f"Based STRICTLY on the Document Content below (NEVER invent facts, numbers, or components not written in the text), "
            f"generate {count} short viva questions numbered 1 to {count}, each followed immediately by a concise 1-sentence Answer ('Answer: ...').\n\n"
            f"Document Content:\n{ctx}"
        )
        prompt = f"Generate {count} short viva questions with brief 1-sentence answers" + (f" focusing on {topic}" if topic else ".")
        reply = self._run_llm(llm_engine, sys_prompt, prompt)
        if not reply:
            lines = []
            for idx, ch in enumerate(chunks[:count], start=1):
                flat = re.sub(r"\s+", " ", ch["content"]).strip()
                sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", flat) if len(s.strip()) >= 24]
                ans = (sents[0] if sents else flat)[:180]
                lines.append(f"{idx}. Explain the concept from {ch['filename']} (section {ch['chunk_index'] + 1}).\n   Answer: {ans}")
            reply = "\n\n".join(lines)
        return {"success": True, "mode": "quiz", "sources": sources, "message": reply}
