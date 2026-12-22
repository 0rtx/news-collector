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
NEWS_RETENTION_DAYS = 7
NEWS_PAGE_LIMIT = 140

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


def save_collection(name, items, partial="", **metadata):
    details = source_metadata()
    if partial:
        details.update(status="partial", last_error=partial)
        print(f"{name}: {partial}")
    save_json(name, {**details, **metadata, "items": items})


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
    partial = "市场热度已更新，补采达到分页上限"
    for page in range(1, 33):
        try:
            roll = fetch_cls_page(last)
        except Exception:
            if page == 1:
                raise
            partial = f"市场热度已部分更新，第 {page} 页读取失败"
            break
        if not roll:
            partial = ""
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
            if page == 1:
                raise RuntimeError("财联社分页未返回有效时间字段")
            partial = f"市场热度已部分更新，第 {page} 页缺少时间"
            break
        oldest = min(cts)
        if oldest < cutoff:
            partial = ""
            break
        if last and oldest >= int(last):
            partial = "市场热度已部分更新，分页未返回更早记录"
            break
        last = str(oldest)
    items = [v for v in store.values() if now - v["ctime"] <= 86400]
    items.sort(key=lambda x: x["reading_num"], reverse=True)
    save_collection("cls.json", items[:30], partial)


def fetch_sina_page(page=1, n=100, before_id=None):
    params = {
        "page": page,
        "page_size": n,
        "zhibo_id": 152,
        "tag_id": 0,
        "dire": "f",
        "dpc": 1,
    }
    if before_id is not None:
        params.update(id=before_id, type=1)
    url = "https://zhibo.sina.com.cn/api/zhibo/feed?" + urllib.parse.urlencode(params)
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


def update_sina(backfill_days=None):
    if backfill_days is None:
        backfill_days = int(os.environ.get("NEWS_BACKFILL_DAYS", "1"))
    if not 1 <= backfill_days <= NEWS_RETENTION_DAYS:
        raise ValueError(f"NEWS_BACKFILL_DAYS must be between 1 and {NEWS_RETENTION_DAYS}")
    existing = load_json("news.json", {"items": []})
    store = {x["id"]: x for x in existing.get("items", [])}
    scan_cutoff = (datetime.now(TZ) - timedelta(days=backfill_days)).strftime("%Y-%m-%d %H:%M:%S")
    retention_cutoff = (datetime.now(TZ) - timedelta(days=NEWS_RETENTION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    partial = f"快讯已更新，补采达到 {NEWS_PAGE_LIMIT} 页上限"
    previous_page_ids = None
    cursor_id = None
    for page in range(1, NEWS_PAGE_LIMIT + 1):
        feed = None
        for attempt in range(3):
            try:
                feed = fetch_sina_page(1, before_id=cursor_id)
                break
            except Exception as exc:
                if attempt < 2:
                    time.sleep(attempt + 1)
                    continue
                if page == 1:
                    raise
                partial = f"快讯已部分更新，第 {page} 页连续读取失败: {exc}"
        if feed is None:
            break
        if not feed:
            partial = ""
            break
        page_times = []
        page_ids = set()
        for it in feed:
            item = parse_sina_item(it)
            if item["id"] is not None:
                page_ids.add(str(item["id"]))
                store[item["id"]] = item
                if item["time"]:
                    page_times.append(item["time"])
        if previous_page_ids and page_ids == previous_page_ids:
            partial = f"新浪快讯接口重复返回数据，第 {page} 页后停止补采"
            break
        previous_page_ids = page_ids
        numeric_ids = [int(item_id) for item_id in page_ids if item_id.isdigit()]
        if not numeric_ids:
            partial = f"新浪快讯第 {page} 页未返回可用翻页标识"
            break
        next_cursor = min(numeric_ids)
        if cursor_id is not None and next_cursor >= cursor_id:
            partial = f"新浪快讯翻页标识未推进，第 {page} 页后停止补采"
            break
        cursor_id = next_cursor
        if (page_times and min(page_times) < scan_cutoff) or len(feed) < 100:
            partial = ""
            break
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
            if item["time"] and item["time"] >= retention_cutoff:
                store[item["id"]] = item
        print(f"社区源 {source}: OK")
    items = [v for v in store.values() if v["time"] >= retention_cutoff]
    items.sort(key=lambda x: x["time"], reverse=True)
    save_collection(
        "news.json", items, partial, retention_days=NEWS_RETENTION_DAYS
    )


def update_ann():
    existing = load_json("ann.json", {"items": []})
    store = {x["id"]: x for x in existing.get("items", [])}
    cutoff = (datetime.now(TZ) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    seen = set()
    partial = "已更新已取得的公告，补采达到分页上限"
    for page in range(1, 21):
        url = (
            "https://np-anotice-stock.eastmoney.com/api/security/ann"
            f"?sr=-1&page_size=50&page_index={page}&ann_type=A&client_source=web&f_node=0&s_node=0"
        )
        try:
            raw = http_get(url, "https://data.eastmoney.com/", timeout=10)
            data = json.loads(raw.decode("utf-8", "replace"))
            payload = data.get("data") or {}
            rows = payload.get("list")
            if not isinstance(rows, list):
                raise ValueError("公告接口未返回列表")
        except Exception as exc:
            if not seen:
                raise
            partial = f"已更新已取得的公告，第 {page} 页读取失败"
            print(f"公告第 {page} 页读取失败: {exc}")
            break
        if not rows:
            partial = ""
            break
        page_ids = {it.get("art_code") for it in rows if it.get("art_code")}
        if not page_ids - seen:
            if not seen:
                raise ValueError("公告接口未返回有效编号")
            partial = "公告接口重复返回同一页"
            break
        seen.update(page_ids)
        page_times = []
        for it in rows:
            codes = it.get("codes") or []
            name = codes[0].get("short_name", "") if codes else ""
            code = codes[0].get("stock_code", "") if codes else ""
            cols = it.get("columns") or []
            category = cols[0].get("column_name", "") if cols else ""
            art = it.get("art_code") or ""
            date = (it.get("notice_date") or "")[:10]
            display_time = (it.get("display_time") or "")[:19].replace("T", " ")
            if len(display_time) >= 16:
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
                "time": display_time[:16],
                "url": f"https://data.eastmoney.com/notices/detail/{code}/{art}.html"
                if re.fullmatch(r"\d{6}", code) and re.fullmatch(r"AN\d+", art)
                else f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf",
            }
        total = payload.get("total_hits")
        if (page_times and min(page_times) < cutoff) or (
            str(total).isdigit() and len(seen) >= int(total)
        ):
            partial = ""
            break
    items = [
        v for v in store.values()
        if (v.get("time") or v.get("date", "")) >= (
            cutoff[:16] if v.get("time") else cutoff[:10]
        )
    ]
    items.sort(key=lambda x: x.get("time") or x.get("date", ""), reverse=True)
    save_collection("ann.json", items, partial)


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
