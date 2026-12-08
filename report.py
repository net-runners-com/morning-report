#!/usr/bin/env python3
"""朝イチ報告: 日本のSNS/検索トレンドを集めて1枚のレポートにする。

依存は標準ライブラリのみ（websearch/claudehac とは独立に動く）。
  python3 report.py            # JP のレポートを表示
  python3 report.py --json     # 生データを JSON で出力

ソース（すべて無キーの公開API/フィード。検索エンジンのスクレイピングはしない）:
  Google Trends（急上昇の公式RSS）/ Wikipedia日本語版の閲覧数 / Googleニュース
  Hacker News / Bluesky / Mastodon / はてなブックマーク / X(trends24.in経由、HTMLパース)
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import email.utils
import hashlib
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = "Mozilla/5.0 (compatible; morning-report/1.0)"
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "morning-report")
TTL = 900


def _fetch(url, accept="*/*", timeout=20, ttl=TTL):
    path = os.path.join(CACHE, hashlib.sha256(url.encode()).hexdigest())
    try:
        if ttl and time.time() - os.path.getmtime(path) < ttl:
            return open(path, encoding="utf-8").read()
    except OSError:
        pass
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    body = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
    try:
        os.makedirs(CACHE, exist_ok=True)
        open(path, "w", encoding="utf-8").write(body)
    except OSError:
        pass
    return body


def _hit(title, url="", content="", date=""):
    return {"title": title, "url": url, "content": content, "date": date}


def _strip(tag):
    return tag.rsplit("}", 1)[-1]


def _traffic_num(s):
    s = s.replace("+", "").replace(",", "").strip().upper()
    try:
        return int(float(s[:-1]) * 1000) if s.endswith("K") else int(float(s[:-1]) * 1_000_000) if s.endswith("M") else int(s)
    except ValueError:
        return 0


# ---- Google Trends（急上昇の公式RSS） --------------------------------------------------
def t_google(n):
    root = ET.fromstring(_fetch("https://trends.google.com/trending/rss?geo=JP", "application/rss+xml"))
    rows = []
    for item in root.iter("item"):
        f = {_strip(c.tag): (c.text or "").strip() for c in item if _strip(c.tag) != "news_item"}
        news = [{_strip(x.tag): (x.text or "").strip() for x in c} for c in item if _strip(c.tag) == "news_item"]
        titles = " / ".join(x.get("news_item_title", "") for x in news[:2] if x.get("news_item_title"))
        rows.append({"term": f.get("title", ""), "traffic": f.get("approx_traffic", ""),
                     "url": (news[0].get("news_item_url") if news else "") or "https://trends.google.com/trending?geo=JP", "news": titles})
    rows.sort(key=lambda r: -_traffic_num(r["traffic"]))
    return [_hit(r["term"], r["url"], f"検索 {r['traffic'] or '?'} / {r['news']}".strip(" /")) for r in rows[:n]]


# ---- Wikipedia日本語版 閲覧数 ------------------------------------------------------------
_WIKI_SKIP_PREFIX = ("特別:", "Wikipedia:", "Portal:", "Category:", "Help:", "Template:", "File:", "Talk:", "User:", "ノート:")
_WIKI_SKIP = {"メインページ"}


def t_wiki(n):
    for back in range(2, 7):
        d = dt.date.today() - dt.timedelta(days=back)
        try:
            j = json.loads(_fetch(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top-per-country/JP/all-access/{d:%Y/%m/%d}", "application/json", ttl=3600))
            break
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    else:
        raise RuntimeError("Wikipediaの集計が見つからない")
    out = []
    for a in j["items"][0]["articles"]:
        t = a["article"]
        if t in _WIKI_SKIP or t.startswith(_WIKI_SKIP_PREFIX):
            continue
        views = a.get("views_ceil") or a.get("views")
        out.append(_hit(t.replace("_", " "), f"https://ja.wikipedia.org/wiki/{urllib.parse.quote(t, safe=':()_,\'!')}", f"{views:,} 閲覧"))
        if len(out) >= n:
            break
    return out


# ---- Googleニュース ------------------------------------------------------------------
def t_news(n):
    root = ET.fromstring(_fetch("https://news.google.com/rss?hl=ja&gl=JP&ceid=JP:ja", "application/rss+xml"))
    out = []
    for it in root.iter("item"):
        f = {_strip(c.tag): (c.text or "").strip() for c in it}
        out.append(_hit(f.get("title", ""), f.get("link", ""), f.get("source", "")))
        if len(out) >= n:
            break
    return out


# ---- 国別の無いソース ----------------------------------------------------------------
def t_hn(n):
    j = json.loads(_fetch(f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage={n}", "application/json", ttl=300))
    return [_hit(h.get("title", ""), h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                 f"{h.get('points', 0)} pts / {h.get('num_comments', 0)} comments") for h in j.get("hits", [])]


def t_bsky(n):
    j = json.loads(_fetch(f"https://api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics?limit={min(n, 25)}", "application/json"))
    return [_hit(t.get("displayName") or t.get("topic", ""), "https://bsky.app" + t.get("link", ""), t.get("description", "")) for t in j.get("topics", [])]


def t_mastodon(n):
    j = json.loads(_fetch(f"https://mastodon.social/api/v1/trends/tags?limit={min(n, 20)}", "application/json"))
    out = []
    for t in j:
        h = t.get("history", [])[:2]
        uses = sum(int(x.get("uses", 0)) for x in h)
        out.append(_hit("#" + t.get("name", ""), t.get("url", ""), f"直近2日 {uses} 投稿"))
    return out


def t_hatena(n):
    root = ET.fromstring(_fetch("https://b.hatena.ne.jp/hotentry.rss", "application/rss+xml"))
    out = []
    for it in root.iter():
        if _strip(it.tag) != "item":
            continue
        f = {_strip(c.tag): (c.text or "").strip() for c in it}
        out.append(_hit(f.get("title", ""), f.get("link", ""), f"{f.get('bookmarkcount', '?')} users"))
        if len(out) >= n:
            break
    return out


# ---- X（trends24.in 経由。公式無料APIが無いためHTMLを読む。構造が変わると失敗する）--------------
_X_LI = re.compile(r'<a href="([^"]+)" class=trend-link>(.*?)</a><span class=tweet-count data-count="?([^">]*)"?>([^<]*)</span>')


def t_x(n):
    body = _fetch("https://trends24.in/japan/", "text/html")
    m = re.search(r"<div class=list-container><h3 class=title data-timestamp=[\d.]+>.*?<ol class=trend-card__list>(.*?)</ol>", body, re.S)
    if not m:
        raise RuntimeError("trends24.in のページ構造が変わった")
    out = []
    for url, name, count, _label in (mm.groups() for mm in _X_LI.finditer(m.group(1))):
        out.append(_hit(html_lib.unescape(name), html_lib.unescape(url),
                         f"Xトレンド（約{int(count):,}件）" if count.isdigit() else "Xトレンド"))
        if len(out) >= n:
            break
    return out


SOURCES = {"google": t_google, "wiki": t_wiki, "news": t_news, "hn": t_hn, "bsky": t_bsky, "mastodon": t_mastodon, "hatena": t_hatena, "x": t_x}
LABEL = {"google": "Google Trends", "wiki": "Wikipedia", "news": "Googleニュース", "hn": "Hacker News",
         "bsky": "Bluesky", "mastodon": "Mastodon", "hatena": "はてブ", "x": "X"}

_CJK_RUN = re.compile(r"[一-鿿゠-ヿ]{2,}")
_ASCII_WORD = re.compile(r"[A-Za-z0-9]{3,}")


def _keywords(title):
    """漢字/カタカナの連続は部分文字列(2〜6文字)まで、英数字は3文字以上の単語を1語として拾う。
    日本語は分かち書きが無いため、固有名詞の揺れ（「麻枝」/「麻枝さん」）を部分文字列一致で吸収する。"""
    out = {w.lower() for w in _ASCII_WORD.findall(title)}
    for run in _CJK_RUN.findall(title):
        for ln in range(2, min(len(run), 6) + 1):
            for i in range(len(run) - ln + 1):
                out.add(run[i : i + ln])
    return out


def collect(n_per_source=6):
    results = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fn, n_per_source): name for name, fn in SOURCES.items()}
        for f in cf.as_completed(futs):
            name = futs[f]
            try:
                results[name] = f.result()
            except Exception as e:
                print(f"[warn] {name}: {type(e).__name__}: {e}", file=sys.stderr)
                results[name] = []
    return results


def cross_source_hits(results):
    """2ソース以上で同じ語を含む見出しをまとめる（裏取り的な話題の検出）。"""
    tagged = []
    for src, hits in results.items():
        for h in hits:
            tagged.append((src, h, _keywords(h["title"])))
    picked = []
    seen_pairs = set()
    for i, (src_a, hit_a, kw_a) in enumerate(tagged):
        if not kw_a:
            continue
        matches = []
        for src_b, hit_b, kw_b in tagged:
            if src_b == src_a or not (kw_a & kw_b):
                continue
            matches.append(src_b)
        if matches:
            key = (src_a, hit_a["title"])
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            picked.append((hit_a, src_a, sorted(set(matches))))
    return picked


def render_text(results):
    today = dt.date.today().isoformat()
    lines = [f"=== 朝イチ報告 {today}（JP） ===", ""]

    cross = cross_source_hits(results)
    if cross:
        lines.append("## 複数ソースで出ている話題")
        seen_titles = set()
        for hit, src, others in cross:
            if hit["title"] in seen_titles:
                continue
            seen_titles.add(hit["title"])
            srcs = ", ".join(LABEL[s] for s in [src, *others])
            lines.append(f"- {hit['title']} 【{srcs}】")
        lines.append("")

    for name in ("google", "news", "wiki", "x", "hatena", "hn", "bsky", "mastodon"):
        hits = results.get(name, [])
        if not hits:
            continue
        lines.append(f"## {LABEL[name]}")
        for h in hits:
            lines.append(f"- {h['title']}" + (f"（{h['content']}）" if h.get("content") else ""))
            if h.get("url"):
                lines.append(f"  {h['url']}")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-n", type=int, default=6, help="ソースごとの件数（既定6）")
    ap.add_argument("--json", action="store_true", help="JSON で出力")
    a = ap.parse_args()
    results = collect(a.n)
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(render_text(results))


if __name__ == "__main__":
    main()
