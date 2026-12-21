#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 GitHub Actions 中运行：抓取新闻数据并写入 docs/data/*.json。

三个数据源：
  - 新浪财经 7x24 快讯 -> docs/data/news.json
  - 财联社电报（按阅读量） -> docs/data/cls.json
  - 东方财富上市公司公告 -> docs/data/ann.json

每次运行会读取上一次的数据文件并合并、剔除超过 24 小时的内容，实现全天累积。
"""

import hashlib
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, "docs", "data")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# 社区维护的 RSSHub 公共实例。它们作为新浪快讯的补充，单个实例不可用时会跳过。
COMMUNITY_FEEDS = (
    ("36氪", (
        "https://rsshub.rss.tips/36kr/newsflashes",
        "https://rsshub.ktachibana.party/36kr/newsflashes",
    )),
    ("金十数据", (
        "https://rsshub.gneko.io/jin10",
        "https://rsshub.rss.tips/jin10",
    )),
)


def http_get(url, referer, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Referer": referer, "Accept": "*/*"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_json(name, default):
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(name, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, name)
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(temp_path, path)


def source_metadata():
    updated = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "updated": updated,
        "last_attempt": updated,
        "status": "ok",
        "last_error": "",
    }


def mark_source_failure(name, error):
    existing = load_json(name, {"items": []})
    existing["last_attempt"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    existing["status"] = "error"
    existing["last_error"] = str(error)[:300]
    save_json(name, existing)


def cls_sign(params):
    qs = "&".join(f"{k}={v}" for k, v in sorted(params, key=lambda x: x[0]))
    sha1_hex = hashlib.sha1(qs.encode("utf-8")).hexdigest()
    return hashlib.md5(sha1_hex.encode("utf-8")).hexdigest()


def fetch_cls_page(last_time, rn=50):
    params = [
        ("appName", "CailianpressWeb"),
        ("last_time", last_time),
        ("os", "web"),
        ("refresh_type", "1"),
        ("rn", str(rn)),
        ("sv", "7.7.5"),
    ]
    qs = urllib.parse.urlencode(params + [("sign", cls_sign(params))])
    raw = http_get("https://www.cls.cn/v1/roll/get_roll_list?" + qs, "https://www.cls.cn/")
    data = json.loads(raw.decode("utf-8", "replace"))
    return data.get("data", {}).get("roll_data") or []


def update_cls():
    existing = load_json("cls.json", {"items": []})
    store = {str(x["id"]): x for x in existing.get("items", [])}
    now = time.time()
    cutoff = now - 86400
    last = ""
    reached_cutoff = False
    for _ in range(32):
        roll = fetch_cls_page(last)
        if not roll:
            reached_cutoff = True
            break
        cts = []
        for it in roll:
            ctime = int(it.get("ctime") or 0)
            if ctime <= 0:
                continue
            cts.append(ctime)
            rid = it.get("id")
            if rid is None or now - ctime > 86400:
                continue
            text = (it.get("content") or "").strip()
            title = (it.get("title") or "").strip()
            store[str(rid)] = {
                "id": rid,
                "ctime": ctime,
                "time": datetime.fromtimestamp(ctime, TZ).strftime("%m-%d %H:%M"),
                "text": text or title,
                "reading_num": int(it.get("reading_num") or 0),
                "level": str(it.get("level") or ""),
                "url": f"https://www.cls.cn/detail/{rid}",
            }
        if not cts:
            raise RuntimeError("财联社分页未返回有效时间字段")
        oldest = min(cts)
        if oldest < cutoff:
            reached_cutoff = True
            break
        last = str(oldest)
    if not reached_cutoff:
        raise RuntimeError("财联社补采集达到分页上限，数据可能不完整")
    items = [v for v in store.values() if now - v["ctime"] <= 86400]
    items.sort(key=lambda x: x["reading_num"], reverse=True)
    save_json("cls.json", {**source_metadata(), "items": items[:30]})


def fetch_sina_page(page, n=100):
    url = (
        f"https://zhibo.sina.com.cn/api/zhibo/feed"
        f"?page={page}&page_size={n}&zhibo_id=152&tag_id=0&dire=f&dpc=1"
    )
    raw = http_get(url, "https://finance.sina.com.cn")
    data = json.loads(raw.decode("utf-8", "replace"))
    return data["result"]["data"]["feed"]["list"]


def parse_sina_item(it):
    docurl = it.get("docurl") or ""
    try:
        ext = json.loads(it.get("ext") or "{}")
        if ext.get("docurl"):
            docurl = ext["docurl"]
    except Exception:
        pass
    tags = [
        t.get("name")
        for t in (it.get("tag") or [])
        if t.get("name")
        and any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in t["name"])
    ]
    return {
        "id": it.get("id"),
        "text": (it.get("rich_text") or "").strip(),
        "time": it.get("create_time") or "",
        "tags": tags,
        "url": docurl,
        "source": "新浪财经",
    }


def strip_html(value):
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_rss_datetime(value):
    if not value:
        return ""
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError):
        return ""


def fetch_community_feed(source, url):
    raw = http_get(url, "https://rsshub.app/", timeout=20)
    root = ET.fromstring(raw)
    items = []
    for node in root.findall("./channel/item"):
        title = strip_html(node.findtext("title", ""))
        description = strip_html(node.findtext("description", ""))
        link = (node.findtext("link", "") or "").strip()
        guid = (node.findtext("guid", "") or link or title).strip()
        published = parse_rss_datetime(node.findtext("pubDate", ""))
        if not title and not description:
            continue
        stable_id = "community:" + hashlib.sha1(guid.encode("utf-8")).hexdigest()[:20]
        items.append(
            {
                "id": stable_id,
                "text": title + (" " + description if description and description != title else ""),
                "time": published,
                "tags": ["社区", source],
                "url": link,
                "source": source,
            }
        )
    return items


def update_sina():
    existing = load_json("news.json", {"items": []})
    store = {x["id"]: x for x in existing.get("items", [])}
    cutoff = (datetime.now(TZ) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    reached_end = False
    for page in range(1, 21):
        feed = fetch_sina_page(page)
        if not feed:
            reached_end = True
            break
        page_times = []
        for it in feed:
            item = parse_sina_item(it)
            if item["id"] is not None:
                store[item["id"]] = item
                if item["time"]:
                    page_times.append(item["time"])
        if page_times and min(page_times) < cutoff:
            reached_end = True
            break
        if len(feed) < 100:
            reached_end = True
            break
    if not reached_end:
        raise RuntimeError("新浪快讯补采集达到分页上限，数据可能不完整")
    for source, urls in COMMUNITY_FEEDS:
        feed_items = None
        errors = []
        for url in urls:
            try:
                feed_items = fetch_community_feed(source, url)
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
        if feed_items is None:
            print(f"社区源 {source}: SKIPPED ({'; '.join(errors)})")
            continue
        for item in feed_items:
            if item["time"] and item["time"] >= cutoff:
                store[item["id"]] = item
        print(f"社区源 {source}: OK")
    items = [v for v in store.values() if v["time"] >= cutoff]
    items.sort(key=lambda x: x["time"], reverse=True)
    save_json("news.json", {**source_metadata(), "items": items})


def update_ann():
    existing = load_json("ann.json", {"items": []})
    store = {x["id"]: x for x in existing.get("items", [])}
    cutoff = (datetime.now(TZ) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    reached_end = False
    for page in range(1, 11):
        url = (
            "https://np-anotice-stock.eastmoney.com/api/security/ann"
            f"?sr=-1&page_size=40&page_index={page}&ann_type=A&client_source=web&f_node=0&s_node=0"
        )
        raw = http_get(url, "https://data.eastmoney.com/")
        data = json.loads(raw.decode("utf-8", "replace"))
        rows = (data.get("data") or {}).get("list") or []
        if not rows:
            reached_end = True
            break
        page_times = []
        for it in rows:
            codes = it.get("codes") or []
            name = codes[0].get("short_name", "") if codes else ""
            code = codes[0].get("stock_code", "") if codes else ""
            cols = it.get("columns") or []
            category = cols[0].get("column_name", "") if cols else ""
            art = it.get("art_code") or ""
            date = (it.get("notice_date") or "")[:10]
            display_time = (it.get("display_time") or "")[:19]
            if display_time:
                page_times.append(display_time)
            if not art:
                continue
            store[art] = {
                "id": art,
                "title": (it.get("title") or "").strip(),
                "name": name,
                "code": code,
                "category": category,
                "date": date,
                "time": (it.get("display_time") or "")[:16],
                "url": f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf",
            }
        if page_times and min(page_times) < cutoff:
            reached_end = True
            break
        if len(rows) < 40:
            reached_end = True
            break
    if not reached_end:
        raise RuntimeError("东方财富公告补采集达到分页上限，数据可能不完整")
    items = [v for v in store.values() if v.get("time") and v["time"] >= cutoff[:16]]
    items.sort(key=lambda x: x["time"], reverse=True)
    save_json("ann.json", {**source_metadata(), "items": items})


def main():
    failed = False
    sources = (
        (update_sina, "news.json"),
        (update_cls, "cls.json"),
        (update_ann, "ann.json"),
    )
    for fn, filename in sources:
        try:
            fn()
            print(f"{fn.__name__}: OK")
        except Exception as exc:  # noqa: BLE001
            failed = True
            print(f"{fn.__name__}: FAILED ({exc})")
            try:
                mark_source_failure(filename, exc)
            except Exception as status_exc:  # noqa: BLE001
                print(f"{filename}: status write failed ({status_exc})")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
