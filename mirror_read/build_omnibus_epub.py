#!/usr/bin/env python3
"""v4 Four-in-One E-Ink Star-Badged Omnibus EPUB compiler, spine extractor, and history ledger builder.

Verified on small mobile color e-ink (Bigme HiBreak Pro C), 10.3" e-ink tablets (iReader Smart X3 Pro / Boox),
and WeRead across iOS / Android / macOS:
1. Front 3 chapters (① 为什么推荐这本书给你, ② 全书拆书（15分钟通读）, ③ 目录结构与逐章摘要) use zero-indent
   full-width `<p>` paragraphs; strictly forbids `<ul>`, `<ol>`, `<blockquote>`, `<pre>`, or dead cross-file `<a href>`.
2. Automatically detects and strips dead static HTML Table-of-Contents pages inside the original book spine.
3. Stamps `【★必读】` / `【☆选读】` / `【可略】` synchronously onto BOTH `toc.ncx` entries AND every chapter's
   in-body heading (`<h1>~<h4>` or Calibre `<p>` title nodes) without duplicating sections in `toc.ncx`.
4. Automatically converts oversized internal illustrations to 8-bit e-ink grayscale JPEG (`<= 840px`, `quality=48`)
   only when the packed EPUB exceeds `max_mb` (default `3.9 MB`).
"""

from __future__ import annotations

import argparse
import html
import io
import json
import logging
import os
import pathlib
import re
import shutil
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from typing import Any

import yaml

logger = logging.getLogger("mirror_read.omnibus")

CO_CSS = """
body {
  margin: 0;
  padding: 0;
  text-align: left;
  line-height: 1.75;
}
h1 {
  font-size: 1.32em;
  font-weight: bold;
  margin: 1.1em 0 0.65em 0;
  padding: 0;
  text-align: left;
  text-indent: 0;
  line-height: 1.38;
}
h2 {
  font-size: 1.14em;
  font-weight: bold;
  margin: 1.05em 0 0.45em 0;
  padding: 0;
  text-align: left;
  text-indent: 0;
  line-height: 1.4;
}
h3 {
  font-size: 1.04em;
  font-weight: bold;
  margin: 0.95em 0 0.35em 0;
  padding: 0;
  text-align: left;
  text-indent: 0;
  line-height: 1.42;
}
p {
  margin: 0 0 0.78em 0;
  padding: 0;
  text-indent: 0;
  text-align: left;
}
p.diag {
  margin: 0.55em 0 0.8em 0;
  padding: 0.45em 0.5em;
  border-left: 2px solid #666;
  text-indent: 0;
  text-align: left;
  font-size: 0.94em;
}
"""


class _PlainTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chunks: list[str] = []
        self.headings: list[tuple[str, str]] = []
        self._in_h = False
        self._h_buf: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip = True
        elif tag in ("h1", "h2", "h3", "h4"):
            self._in_h = True
            self._h_buf = []
        elif tag in ("p", "div", "li", "br", "tr", "blockquote", "h1", "h2", "h3", "h4"):
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = False
        elif tag in ("h1", "h2", "h3", "h4"):
            self._in_h = False
            ht = re.sub(r"\s+", " ", "".join(self._h_buf)).strip()
            if ht:
                self.headings.append((tag, ht))
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.chunks.append(data)
        if self._in_h:
            self._h_buf.append(data)


def extract_epub_spine_and_text(epub_path: str | os.PathLike[str], out_dir: str | os.PathLike[str]) -> tuple[pathlib.Path, pathlib.Path]:
    """Extract OPF-relative spine chapter map (`spine.json`) and full plain text (`full_book.txt`) for `ljg-book`."""
    ep = pathlib.Path(epub_path)
    od = pathlib.Path(out_dir)
    od.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(ep, "r") as zf:
        cxml = ET.fromstring(zf.read("META-INF/container.xml"))
        c_ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
        rf = cxml.find(".//c:rootfile", c_ns)
        if rf is None:
            raise RuntimeError("EPUB 缺少 META-INF/container.xml rootfile")
        opf_path = rf.attrib["full-path"]
        opf_dir = pathlib.PurePosixPath(opf_path).parent
        opf = ET.fromstring(zf.read(opf_path))
        o_ns = {"opf": "http://www.idpf.org/2007/opf"}

        manifest: dict[str, tuple[str, str]] = {}
        ncx_href: str | None = None
        for item in opf.findall(".//opf:manifest/opf:item", o_ns):
            iid = item.attrib["id"]
            href = item.attrib["href"]
            mt = item.attrib.get("media-type", "")
            manifest[iid] = (href, mt)
            if "ncx" in mt or href.endswith(".ncx"):
                ncx_href = href

        spine_ids = [ir.attrib["idref"] for ir in opf.findall(".//opf:spine/opf:itemref", o_ns)]
        ncx_map: dict[str, list[tuple[str, str]]] = {}
        if ncx_href:
            ncx_full = str(opf_dir / ncx_href) if str(opf_dir) != "." else ncx_href
            ncx_dir = pathlib.PurePosixPath(ncx_full).parent
            ncx_xml = ET.fromstring(zf.read(ncx_full))
            n_ns = {"n": "http://www.daisy.org/z3986/2005/ncx/"}
            for np in ncx_xml.findall(".//n:navPoint", n_ns):
                lbl_el = np.find(".//n:navLabel/n:text", n_ns)
                cnt_el = np.find("n:content", n_ns)
                if lbl_el is None or cnt_el is None:
                    continue
                lbl = "".join(lbl_el.itertext()).strip()
                src = cnt_el.attrib.get("src", "")
                base_src = src.split("#")[0]
                full_target = os.path.normpath(os.path.join(str(ncx_dir), base_src)).replace("\\", "/")
                rel_to_opf = os.path.relpath(full_target, "." if str(opf_dir) == "." else str(opf_dir)).replace("\\", "/")
                ncx_map.setdefault(rel_to_opf, []).append((src, lbl))

        spine_report: list[dict[str, Any]] = []
        full_text_parts: list[str] = []
        total_chars = 0
        for idx, sid in enumerate(spine_ids):
            href, _ = manifest[sid]
            full_p = str(opf_dir / href) if str(opf_dir) != "." else href
            raw = zf.read(full_p).decode("utf-8", errors="ignore")
            te = _PlainTextExtractor()
            te.feed(raw)
            txt = re.sub(r"\n{3,}", "\n\n", "".join(te.chunks)).strip()
            total_chars += len(txt)
            spine_report.append(
                {
                    "idx": idx,
                    "id": sid,
                    "href_rel_to_opf": href,
                    "chars": len(txt),
                    "ncx_labels": ncx_map.get(href, []),
                    "headings": te.headings[:8],
                }
            )
            full_text_parts.append(f"\n\n===== [SPINE {idx} | {href} | chars={len(txt)}] =====\n")
            if ncx_map.get(href):
                full_text_parts.append("NCX: " + " / ".join(f"{l} ({s})" for s, l in ncx_map[href]) + "\n")
            full_text_parts.append(txt)

    spine_json = od / "spine.json"
    full_txt = od / "full_book.txt"
    spine_json.write_text(
        json.dumps({"opf_path": opf_path, "total_chars": total_chars, "spine": spine_report}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    full_txt.write_text("".join(full_text_parts), encoding="utf-8")
    return spine_json, full_txt


def strip_frontmatter(md_text: str) -> str:
    if md_text.startswith("---\n"):
        end_idx = md_text.find("\n---\n", 4)
        if end_idx != -1:
            return md_text[end_idx + 5 :].strip()
    return md_text.strip()


def format_inline(text: str) -> str:
    escaped = html.escape(text.strip())
    escaped = re.sub(r"\$([^$]+)\$", r"\1", escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"「\1」", escaped)
    escaped = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", escaped)
    return escaped


def md_to_xhtml(md_path: str, doc_title: str, css_href: str, promote_h1_as_section: bool = False) -> str:
    with open(md_path, "r", encoding="utf-8") as fp:
        raw = strip_frontmatter(fp.read())
    lines = raw.splitlines()
    body_parts: list[str] = []
    if promote_h1_as_section:
        body_parts.append(f"<h1>{html.escape(doc_title)}</h1>")

    in_code = False
    code_lines: list[str] = []
    for line in lines:
        s = line.rstrip()
        if s.startswith("```"):
            if not in_code:
                in_code = True
                code_lines = []
            else:
                in_code = False
                cleaned = [cl.strip() for cl in code_lines if cl.strip()]
                if cleaned:
                    joined = " ｜ ".join(re.sub(r"\s{2,}", " ", c) for c in cleaned)
                    body_parts.append(f'<p class="diag"><strong>【结构示意图】</strong>{html.escape(joined)}</p>')
            continue
        if in_code:
            code_lines.append(s)
            continue
        if not s.strip() or re.match(r"^-{3,}$", s.strip()):
            continue
        if s.startswith("# "):
            tag = "h2" if promote_h1_as_section else "h1"
            body_parts.append(f"<{tag}>{format_inline(s[2:])}</{tag}>")
        elif s.startswith("## "):
            body_parts.append(f"<h2>{format_inline(s[3:])}</h2>")
        elif s.startswith("### "):
            body_parts.append(f"<h3>{format_inline(s[4:])}</h3>")
        else:
            clean_p = re.sub(r"^(?:[-*+]\s+|\>\s+|\d+\.\s+)", "", s.strip())
            body_parts.append(f"<p>{format_inline(clean_p)}</p>")

    joined_body = "\n".join(body_parts)
    for forbidden in ("<ul", "<ol", "<blockquote", "<a ", "<pre"):
        if forbidden in joined_body:
            raise ValueError(f"前置章节 {doc_title} 出现违禁标签 {forbidden}")

    xhtml = f"""<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">
<head>
  <title>{html.escape(doc_title)}</title>
  <meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>
  <link href="{html.escape(css_href)}" rel="stylesheet" type="text/css"/>
</head>
<body>
{joined_body}
</body>
</html>
"""
    ET.fromstring(xhtml.encode("utf-8"))
    return xhtml


def stamp_chapter_heading(raw_html: str, badge: str) -> str:
    """Stamp `【★必读】` / `【☆选读】` / `【可略】` onto the first main chapter heading (`h1~h4` or Calibre title `<p>`)."""
    if badge in raw_html[:2000]:
        return raw_html
    patterns = [
        r"(<h[1-4][^>]*>(?:\s*<span[^>]*>|\s*<b[^>]*>|\s*<a[^>]*>\s*</a>)*\s*)",
        r'(<p[^>]*class="[^"]*(?:title|chapter|head|calibre_17|calibre17)[^"]*"[^>]*>(?:\s*<span[^>]*>|\s*<b[^>]*>)*\s*)',
        r"(<body[^>]*>(?:\s*<div[^>]*>)*\s*<p[^>]*>(?:\s*<span[^>]*>|\s*<b[^>]*>)*\s*)",
    ]
    for pat in patterns:
        if re.search(pat, raw_html, flags=re.I):
            return re.sub(pat, rf"\1{badge}", raw_html, count=1, flags=re.I)
    raise RuntimeError("未能在章节 HTML 中定位可注入标签的主标题节点")


def pack_epub_dir(src_dir: str, out_epub: str) -> float:
    os.makedirs(os.path.dirname(os.path.abspath(out_epub)), exist_ok=True)
    with zipfile.ZipFile(out_epub, "w") as zout:
        zout.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for root_dir, _, files in os.walk(src_dir):
            for file in sorted(files):
                rel_p = os.path.relpath(os.path.join(root_dir, file), src_dir)
                if rel_p == "mimetype":
                    continue
                zout.write(os.path.join(root_dir, file), rel_p, compress_type=zipfile.ZIP_DEFLATED)
    return os.path.getsize(out_epub) / (1024 * 1024)


def slim_epub_images_if_needed(work_dir: str, out_epub: str, max_mb: float, cover_rel: str | None) -> float:
    size_mb = pack_epub_dir(work_dir, out_epub)
    if size_mb <= max_mb:
        return size_mb

    logger.info("EPUB 初始体积 %.2f MB > %.2f MB，启动电纸书灰度插图瘦身...", size_mb, max_mb)
    from PIL import Image

    for root_dir, _, files in os.walk(work_dir):
        for fn in files:
            if not fn.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            abs_p = os.path.join(root_dir, fn)
            rel_p = os.path.relpath(abs_p, work_dir)
            if cover_rel and os.path.normpath(rel_p) == os.path.normpath(cover_rel):
                continue
            if "cover" in fn.lower():
                continue
            orig_bytes = os.path.getsize(abs_p)
            if orig_bytes < 25 * 1024:
                continue
            try:
                with Image.open(abs_p) as im:
                    gray = im.convert("L")
                    w, h = gray.size
                    if max(w, h) > 840:
                        scale = 840.0 / max(w, h)
                        gray = gray.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    if fn.lower().endswith(".png"):
                        gray.quantize(colors=16).save(buf, format="PNG", optimize=True)
                    else:
                        gray.save(buf, format="JPEG", quality=48, optimize=True)
                    new_data = buf.getvalue()
                    if len(new_data) < orig_bytes:
                        with open(abs_p, "wb") as out_fp:
                            out_fp.write(new_data)
            except Exception as exc:
                logger.warning("插图瘦身跳过 %s: %s", fn, exc)

    new_mb = pack_epub_dir(work_dir, out_epub)
    logger.info("插图瘦身完成：%.2f MB -> %.2f MB", size_mb, new_mb)
    return new_mb


def build_omnibus(
    orig_epub: str,
    title: str,
    why_md: str,
    book_md: str,
    toc_md: str,
    ratings_json: str,
    out_omnibus: str,
    out_guide: str = "",
    dead_toc_hrefs: list[str] | None = None,
    auto_drop_dead_toc: bool = True,
    max_mb: float = 3.9,
) -> float:
    with open(ratings_json, "r", encoding="utf-8") as fp:
        ratings: dict[str, str] = json.load(fp)

    work_dir = tempfile.mkdtemp(prefix="v4_omnibus_")
    try:
        with zipfile.ZipFile(orig_epub, "r") as zin:
            zin.extractall(work_dir)

        container_xml = ET.parse(os.path.join(work_dir, "META-INF", "container.xml")).getroot()
        rootfile_el = container_xml.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
        if rootfile_el is None:
            raise RuntimeError("META-INF/container.xml 缺少 rootfile")
        opf_rel = rootfile_el.attrib["full-path"]
        opf_abs = os.path.join(work_dir, opf_rel)
        opf_dir = os.path.dirname(opf_abs)

        ET.register_namespace("opf", "http://www.idpf.org/2007/opf")
        ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
        opf_tree = ET.parse(opf_abs)
        opf_root = opf_tree.getroot()
        ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}

        new_uid = str(uuid.uuid4())
        display_title = f"{title}（共读标星版）"
        title_el = opf_root.find(".//dc:title", ns)
        if title_el is not None:
            title_el.text = display_title
        for id_el in opf_root.findall(".//dc:identifier", ns):
            id_el.text = new_uid

        manifest = opf_root.find("opf:manifest", ns)
        spine = opf_root.find("opf:spine", ns)
        if manifest is None or spine is None:
            raise RuntimeError("OPF 缺少 manifest 或 spine")

        dead_hrefs = set(dead_toc_hrefs or [])
        if auto_drop_dead_toc:
            for item in manifest.findall("opf:item", ns):
                href = item.attrib.get("href", "")
                if not href.endswith((".html", ".xhtml", ".htm")) or href in ratings:
                    continue
                cand_abs = os.path.join(opf_dir, href)
                if os.path.exists(cand_abs):
                    raw_t = open(cand_abs, "r", encoding="utf-8", errors="ignore").read()
                    link_cnt = len(re.findall(r"<a\s+[^>]*href=", raw_t, flags=re.I))
                    if link_cnt >= 8 and re.search(r">\s*(?:目\s*录|Contents|Table of Contents)\s*<", raw_t, flags=re.I):
                        dead_hrefs.add(href)

        dead_ids: set[str] = set()
        for item in list(manifest.findall("opf:item", ns)):
            href = item.attrib.get("href", "")
            if href in dead_hrefs:
                dead_ids.add(item.attrib["id"])
                manifest.remove(item)
                dead_abs = os.path.join(opf_dir, href)
                if os.path.exists(dead_abs):
                    os.remove(dead_abs)
                logger.info("已剔除原书正文死目录页: %s", href)

        for itemref in list(spine.findall("opf:itemref", ns)):
            if itemref.attrib.get("idref") in dead_ids:
                spine.remove(itemref)

        guide = opf_root.find("opf:guide", ns)
        if guide is not None:
            for ref in list(guide.findall("opf:reference", ns)):
                if any(dh in ref.attrib.get("href", "") for dh in dead_hrefs):
                    guide.remove(ref)

        css_abs = os.path.join(opf_dir, "co_reading.css")
        with open(css_abs, "w", encoding="utf-8") as fp:
            fp.write(CO_CSS.strip() + "\n")

        front_specs: list[tuple[str, str, str, bool]] = [
            ("co_reading_why.xhtml", "① 为什么推荐这本书给你", why_md, False),
            ("co_reading_breakdown.xhtml", "② 全书拆书（15分钟通读）", book_md, True),
            ("co_reading_toc_digest.xhtml", "③ 目录结构与逐章摘要", toc_md, False),
        ]
        for fname, sec_title, md_p, promote_h1 in front_specs:
            xhtml = md_to_xhtml(md_p, sec_title, "co_reading.css", promote_h1_as_section=promote_h1)
            with open(os.path.join(opf_dir, fname), "w", encoding="utf-8") as fp:
                fp.write(xhtml)

        for rel_href, badge in ratings.items():
            ch_abs = os.path.join(opf_dir, rel_href)
            if not os.path.exists(ch_abs):
                raise FileNotFoundError(f"ratings.json 中的章节不存在: {rel_href}")
            raw_ch = open(ch_abs, "r", encoding="utf-8").read()
            stamped_ch = stamp_chapter_heading(raw_ch, badge)
            with open(ch_abs, "w", encoding="utf-8") as fp:
                fp.write(stamped_ch)

        manifest.insert(
            0,
            ET.Element("{http://www.idpf.org/2007/opf}item", {"id": "co_css", "href": "co_reading.css", "media-type": "text/css"}),
        )
        front_ids: list[str] = []
        for idx, (fname, _, _, _) in enumerate(front_specs, start=1):
            fid = f"co_front_{idx}"
            front_ids.append(fid)
            manifest.insert(
                idx,
                ET.Element("{http://www.idpf.org/2007/opf}item", {"id": fid, "href": fname, "media-type": "application/xhtml+xml"}),
            )

        first_idref = spine[0].attrib.get("idref", "") if len(spine) > 0 else ""
        insert_pos = 1 if ("cover" in first_idref.lower() or "titlepage" in first_idref.lower()) else 0
        for offset, fid in enumerate(front_ids):
            spine.insert(insert_pos + offset, ET.Element("{http://www.idpf.org/2007/opf}itemref", {"idref": fid}))

        ncx_href: str | None = None
        cover_rel: str | None = None
        for item in manifest.findall("opf:item", ns):
            mt = item.attrib.get("media-type", "")
            if mt == "application/x-dtbncx+xml" or item.attrib.get("href", "").endswith(".ncx"):
                ncx_href = item.attrib["href"]
            if "cover" in item.attrib.get("id", "").lower() and mt.startswith("image/"):
                cover_rel = os.path.relpath(os.path.join(opf_dir, item.attrib["href"]), work_dir)

        opf_tree.write(opf_abs, encoding="utf-8", xml_declaration=True)

        if ncx_href:
            ncx_abs = os.path.join(opf_dir, ncx_href)
            ncx_dir = os.path.dirname(ncx_abs)
            ET.register_namespace("", "http://www.daisy.org/z3986/2005/ncx/")
            ncx_tree = ET.parse(ncx_abs)
            ncx_root = ncx_tree.getroot()
            n_ns = {"n": "http://www.daisy.org/z3986/2005/ncx/"}

            for meta in ncx_root.findall(".//n:meta", n_ns):
                if meta.attrib.get("name") == "dtb:uid":
                    meta.attrib["content"] = new_uid
            doc_t = ncx_root.find("n:docTitle/n:text", n_ns)
            if doc_t is not None:
                doc_t.text = display_title

            nav_map = ncx_root.find("n:navMap", n_ns)
            if nav_map is not None:
                def walk_nav(parent: ET.Element) -> None:
                    for np in list(parent.findall("n:navPoint", n_ns)):
                        cnt = np.find("n:content", n_ns)
                        lbl = np.find("n:navLabel/n:text", n_ns)
                        src = cnt.attrib.get("src", "") if cnt is not None else ""
                        src_file = src.split("#")[0]
                        src_rel_to_opf = os.path.relpath(os.path.normpath(os.path.join(ncx_dir, src_file)), opf_dir)
                        if src_rel_to_opf in dead_hrefs:
                            parent.remove(np)
                            continue
                        if "#" not in src and src_rel_to_opf in ratings and lbl is not None and lbl.text:
                            badge = ratings[src_rel_to_opf]
                            clean_lbl = lbl.text.strip()
                            if not clean_lbl.startswith(badge):
                                lbl.text = f"{badge}{clean_lbl}"
                        walk_nav(np)

                walk_nav(nav_map)

                for idx, (fname, sec_title, _, _) in enumerate(front_specs):
                    rel_from_ncx = os.path.relpath(os.path.join(opf_dir, fname), ncx_dir)
                    np = ET.Element("{http://www.daisy.org/z3986/2005/ncx/}navPoint", {"id": f"co_nav_{idx + 1}", "playOrder": str(idx + 1)})
                    nl = ET.SubElement(np, "{http://www.daisy.org/z3986/2005/ncx/}navLabel")
                    tx = ET.SubElement(nl, "{http://www.daisy.org/z3986/2005/ncx/}text")
                    tx.text = sec_title
                    ET.SubElement(np, "{http://www.daisy.org/z3986/2005/ncx/}content", {"src": rel_from_ncx})
                    nav_map.insert(idx, np)

                counter = [1]
                def renumber(parent: ET.Element) -> None:
                    for np in parent.findall("{http://www.daisy.org/z3986/2005/ncx/}navPoint"):
                        np.attrib["playOrder"] = str(counter[0])
                        counter[0] += 1
                        renumber(np)

                renumber(nav_map)
                ncx_tree.write(ncx_abs, encoding="utf-8", xml_declaration=True)

        final_mb = slim_epub_images_if_needed(work_dir, out_omnibus, max_mb, cover_rel)
        logger.info("已生成 v4 共读标星版合订本: %s (%.2f MB)", out_omnibus, final_mb)

        if out_guide:
            guide_dir = tempfile.mkdtemp(prefix="v4_guide_")
            try:
                os.makedirs(os.path.join(guide_dir, "META-INF"), exist_ok=True)
                with open(os.path.join(guide_dir, "META-INF", "container.xml"), "w", encoding="utf-8") as fp:
                    fp.write(
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
                        '  <rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
                        '</container>'
                    )
                shutil.copy2(css_abs, os.path.join(guide_dir, "co_reading.css"))
                for fname, _, _, _ in front_specs:
                    shutil.copy2(os.path.join(opf_dir, fname), os.path.join(guide_dir, fname))
                g_uid = str(uuid.uuid4())
                with open(os.path.join(guide_dir, "content.opf"), "w", encoding="utf-8") as fp:
                    fp.write(
                        f"<?xml version='1.0' encoding='utf-8'?>\n"
                        f'<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" unique-identifier="uuid_id" version="2.0">\n'
                        f"  <metadata><dc:title>拆书导读：{html.escape(title)}</dc:title><dc:language>zh-CN</dc:language><dc:identifier id=\"uuid_id\">{g_uid}</dc:identifier></metadata>\n"
                        f"  <manifest>\n"
                        f'    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>\n'
                        f'    <item id="css" href="co_reading.css" media-type="text/css"/>\n'
                        f'    <item id="f1" href="co_reading_why.xhtml" media-type="application/xhtml+xml"/>\n'
                        f'    <item id="f2" href="co_reading_breakdown.xhtml" media-type="application/xhtml+xml"/>\n'
                        f'    <item id="f3" href="co_reading_toc_digest.xhtml" media-type="application/xhtml+xml"/>\n'
                        f"  </manifest>\n"
                        f'  <spine toc="ncx"><itemref idref="f1"/><itemref idref="f2"/><itemref idref="f3"/></spine>\n'
                        f"</package>"
                    )
                with open(os.path.join(guide_dir, "toc.ncx"), "w", encoding="utf-8") as fp:
                    fp.write(
                        f"<?xml version='1.0' encoding='utf-8'?>\n"
                        f'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
                        f'  <head><meta name="dtb:uid" content="{g_uid}"/></head>\n'
                        f"  <docTitle><text>拆书导读：{html.escape(title)}</text></docTitle>\n"
                        f"  <navMap>\n"
                        f'    <navPoint id="n1" playOrder="1"><navLabel><text>① 为什么推荐这本书给你</text></navLabel><content src="co_reading_why.xhtml"/></navPoint>\n'
                        f'    <navPoint id="n2" playOrder="2"><navLabel><text>② 全书拆书（15分钟通读）</text></navLabel><content src="co_reading_breakdown.xhtml"/></navPoint>\n'
                        f'    <navPoint id="n3" playOrder="3"><navLabel><text>③ 目录结构与逐章摘要</text></navLabel><content src="co_reading_toc_digest.xhtml"/></navPoint>\n'
                        f"  </navMap>\n"
                        f"</ncx>"
                    )
                pack_epub_dir(guide_dir, out_guide)
            finally:
                shutil.rmtree(guide_dir, ignore_errors=True)
        return final_mb
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def build_ledger_epub(state_yaml: str, out_epub: str) -> float:
    """Build `往期荐书台账.epub` (permanent anchor inside `历史荐书` preventing empty-folder auto-dissolution)."""
    with open(state_yaml, "r", encoding="utf-8") as fp:
        state: dict[str, Any] = yaml.safe_load(fp) or {}

    batches = state.get("recommendation_batches") or []
    body: list[str] = [
        "<h1>往期荐书台账（常驻「历史荐书」防空夹锚点）</h1>",
        "<p>本册常驻微信读书「历史荐书」分组，确保双周自动轮换时分组永久保留，并汇总历期主轨与副轨荐书记录。</p>",
    ]
    for batch in reversed(batches):
        b_id = html.escape(str(batch.get("batch_id", "")))
        win = html.escape(str(batch.get("window", "")))
        body.append(f"<h2>{b_id}（会话窗口：{win}）</h2>")
        for mb in batch.get("main_books", []):
            t = html.escape(str(mb.get("title", "")))
            dim = html.escape(str(mb.get("dimension", "")))
            body.append(f"<p><strong>【主轨深读】《{t}》</strong>（{dim}）</p>")
        for sb in batch.get("secondary_books", []):
            t = html.escape(str(sb.get("title", "")))
            m_work = html.escape(str(sb.get("matched_14d_work", "")))
            body.append(f"<p><strong>【副轨闲读】《{t}》</strong>——咬合战线：{m_work}</p>")

    tmp_dir = tempfile.mkdtemp(prefix="v4_ledger_")
    try:
        os.makedirs(os.path.join(tmp_dir, "META-INF"), exist_ok=True)
        with open(os.path.join(tmp_dir, "META-INF", "container.xml"), "w", encoding="utf-8") as fp:
            fp.write(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
                '  <rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
                '</container>'
            )
        with open(os.path.join(tmp_dir, "co_reading.css"), "w", encoding="utf-8") as fp:
            fp.write(CO_CSS.strip() + "\n")
        with open(os.path.join(tmp_dir, "ledger.xhtml"), "w", encoding="utf-8") as fp:
            fp.write(
                "<?xml version='1.0' encoding='utf-8'?>\n"
                '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">\n'
                '<head><title>往期荐书台账</title><meta http-equiv="Content-Type" content="text/html; charset=utf-8"/><link href="co_reading.css" rel="stylesheet" type="text/css"/></head>\n'
                f"<body>\n{chr(10).join(body)}\n</body></html>"
            )
        uid = "weread-history-anchor-ledger-v1"
        with open(os.path.join(tmp_dir, "content.opf"), "w", encoding="utf-8") as fp:
            fp.write(
                "<?xml version='1.0' encoding='utf-8'?>\n"
                '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" unique-identifier="uuid_id" version="2.0">\n'
                f'  <metadata><dc:title>往期荐书台账</dc:title><dc:creator>mirror-read</dc:creator><dc:language>zh-CN</dc:language><dc:identifier id="uuid_id">{uid}</dc:identifier></metadata>\n'
                '  <manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/><item id="css" href="co_reading.css" media-type="text/css"/><item id="p1" href="ledger.xhtml" media-type="application/xhtml+xml"/></manifest>\n'
                '  <spine toc="ncx"><itemref idref="p1"/></spine>\n'
                "</package>"
            )
        with open(os.path.join(tmp_dir, "toc.ncx"), "w", encoding="utf-8") as fp:
            fp.write(
                "<?xml version='1.0' encoding='utf-8'?>\n"
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
                f'  <head><meta name="dtb:uid" content="{uid}"/></head>\n'
                "  <docTitle><text>往期荐书台账</text></docTitle>\n"
                '  <navMap><navPoint id="n1" playOrder="1"><navLabel><text>往期荐书台账</text></navLabel><content src="ledger.xhtml"/></navPoint></navMap>\n'
                "</ncx>"
            )
        return pack_epub_dir(tmp_dir, out_epub)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
