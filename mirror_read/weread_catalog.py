"""WeRead (微信读书) live catalog availability & membership-free verifier."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("mirror_read.weread_catalog")


def encode_weread_book_id(book_id: str) -> str:
    """Encode numeric/alphanumeric WeRead `bookId` into WeRead Web's `/web/bookDetail/<id>` path slug."""
    md5_hex = hashlib.md5(book_id.encode("utf-8")).hexdigest()
    prefix = md5_hex[:3]
    if re.fullmatch(r"\d+", book_id):
        chunks = [hex(int(book_id[i : i + 9]))[2:] for i in range(0, len(book_id), 9)]
        type_flag = "3"
    else:
        chunks = ["".join(f"{ord(ch):x}" for ch in book_id)]
        type_flag = "4"

    res = prefix + type_flag + "2" + md5_hex[-2:]
    for idx, chk in enumerate(chunks):
        sz_hex = f"{len(chk):x}"
        if len(sz_hex) == 1:
            sz_hex = "0" + sz_hex
        res += sz_hex + chk
        if idx < len(chunks) - 1:
            res += "g"
    if len(res) < 20:
        res += md5_hex[: 20 - len(res)]
    res += hashlib.md5(res.encode("utf-8")).hexdigest()[:3]
    return res


def search_weread_live_book(keyword: str) -> dict[str, Any] | None:
    """Verify a book on WeRead public search API (`soldout == 0`, preferring `payType == 1048577` Member Free)."""
    q = urllib.parse.quote(keyword)
    url = f"https://weread.qq.com/web/search/global?keyword={q}&maxIdx=0&fragmentSize=120&count=15"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        raw = urllib.request.urlopen(req, timeout=12).read().decode("utf-8", "ignore")
        data = json.loads(raw)
    except Exception as exc:
        logger.warning("微信读书检索失败 (%s): %s", keyword, exc)
        return None

    books = data.get("books") or []
    best_fallback: dict[str, Any] | None = None
    for entry in books:
        bi = entry.get("bookInfo") or {}
        if int(bi.get("soldout") or 0) != 0:
            continue
        bid = str(bi.get("bookId") or "").strip()
        if not bid:
            continue
        encoded_id = encode_weread_book_id(bid)
        pay_type = int(bi.get("payType") or 0)
        item = {
            "bookId": bid,
            "encodedId": encoded_id,
            "title": str(bi.get("title") or "").strip(),
            "author": str(bi.get("author") or "").strip(),
            "publisher": str(bi.get("publisher") or "").strip(),
            "payType": pay_type,
            "memberFree": pay_type == 1048577,
            "detailUrl": f"https://weread.qq.com/web/bookDetail/{encoded_id}",
            "readerUrl": f"https://weread.qq.com/web/reader/{encoded_id}",
        }
        if pay_type == 1048577:
            return item
        if best_fallback is None:
            best_fallback = item
    return best_fallback
