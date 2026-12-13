from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from mirror_read.build_omnibus_epub import (
    build_ledger_epub,
    build_omnibus,
    extract_epub_spine_and_text,
)
from mirror_read.config import ensure_data_layout


class OmnibusEpubTest(unittest.TestCase):
    def _make_sample_epub(self, path: Path) -> None:
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            zf.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
                "</container>",
            )
            zf.writestr(
                "content.opf",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" unique-identifier="uid" version="2.0">'
                '<metadata><dc:title>测试原书</dc:title><dc:language>zh-CN</dc:language><dc:identifier id="uid">orig-1</dc:identifier></metadata>'
                "<manifest>"
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
                '<item id="dead_toc" href="text/toc_inline.html" media-type="application/xhtml+xml"/>'
                '<item id="c1" href="text/ch1.html" media-type="application/xhtml+xml"/>'
                '<item id="c2" href="text/ch2.html" media-type="application/xhtml+xml"/>'
                "</manifest>"
                '<spine toc="ncx"><itemref idref="dead_toc"/><itemref idref="c1"/><itemref idref="c2"/></spine>'
                "</package>",
            )
            links = "".join(f'<p><a href="ch1.html#s{i}">节 {i}</a></p>' for i in range(10))
            zf.writestr(
                "text/toc_inline.html",
                f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>目 录</h1>{links}</body></html>',
            )
            zf.writestr(
                "text/ch1.html",
                '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>第1章 遍历性与生存</h1><p>正文第一段。</p></body></html>',
            )
            zf.writestr(
                "text/ch2.html",
                '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body class="calibre1"><p class="calibre_"><span class="bold">第2章 背景附录</span></p><p>正文第二段。</p></body></html>',
            )
            zf.writestr(
                "toc.ncx",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                '<head><meta name="dtb:uid" content="orig-1"/></head>'
                "<docTitle><text>测试原书</text></docTitle>"
                "<navMap>"
                '<navPoint id="n0" playOrder="1"><navLabel><text>目录</text></navLabel><content src="text/toc_inline.html"/></navPoint>'
                '<navPoint id="n1" playOrder="2"><navLabel><text>第1章 遍历性与生存</text></navLabel><content src="text/ch1.html"/></navPoint>'
                '<navPoint id="n2" playOrder="3"><navLabel><text>第2章 背景附录</text></navLabel><content src="text/ch2.html"/></navPoint>'
                "</navMap></ncx>",
            )

    def test_v4_omnibus_stamps_toc_and_headings_and_strips_dead_toc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            orig = d / "orig.epub"
            self._make_sample_epub(orig)

            sp_json, full_txt = extract_epub_spine_and_text(orig, d / "extracted")
            self.assertTrue(sp_json.is_file())
            self.assertIn("遍历性与生存", full_txt.read_text(encoding="utf-8"))

            why_md = d / "why.md"
            why_md.write_text("# 为什么推荐给你\n\n- 这一行列表符号应被自动展平为零缩进满宽自然段。\n", encoding="utf-8")
            book_md = d / "book.md"
            book_md.write_text("# 核心推演\n\n```text\nA --> B\n```\n\n推演正文。\n", encoding="utf-8")
            toc_md = d / "toc.md"
            toc_md.write_text("# 目录结构与逐章摘要\n\n### 【★必读】第1章 遍历性与生存\n\n核心摘要。\n", encoding="utf-8")
            ratings = d / "ratings.json"
            ratings.write_text(json.dumps({"text/ch1.html": "【★必读】", "text/ch2.html": "【可略】"}, ensure_ascii=False), encoding="utf-8")

            out_omni = d / "out_omni.epub"
            sz = build_omnibus(
                orig_epub=str(orig),
                title="测试原书",
                why_md=str(why_md),
                book_md=str(book_md),
                toc_md=str(toc_md),
                ratings_json=str(ratings),
                out_omnibus=str(out_omni),
            )
            self.assertGreater(sz, 0.0)
            with zipfile.ZipFile(out_omni, "r") as zf:
                names = set(zf.namelist())
                self.assertNotIn("text/toc_inline.html", names)
                why_xhtml = zf.read("co_reading_why.xhtml").decode("utf-8")
                for forbidden in ("<ul", "<ol", "<blockquote", "<pre", "<a "):
                    self.assertNotIn(forbidden, why_xhtml)
                ch1_html = zf.read("text/ch1.html").decode("utf-8")
                ch2_html = zf.read("text/ch2.html").decode("utf-8")
                self.assertIn("<h1>【★必读】第1章 遍历性与生存</h1>", ch1_html)
                self.assertIn("【可略】第2章 背景附录", ch2_html)

                ncx = ET.fromstring(zf.read("toc.ncx"))
                ns = {"n": "http://www.daisy.org/z3986/2005/ncx/"}
                labels = [el.text for el in ncx.findall(".//n:navLabel/n:text", ns)]
                self.assertEqual(
                    labels,
                    [
                        "① 为什么推荐这本书给你",
                        "② 全书拆书（15分钟通读）",
                        "③ 目录结构与逐章摘要",
                        "【★必读】第1章 遍历性与生存",
                        "【可略】第2章 背景附录",
                    ],
                )

            st = ensure_data_layout(d / "data")
            led = d / "data" / "电纸书" / "往期荐书台账.epub"
            self.assertGreater(build_ledger_epub(str(st), str(led)), 0.0)
            self.assertTrue(led.is_file())


if __name__ == "__main__":
    unittest.main()
