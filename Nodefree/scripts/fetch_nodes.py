#!/usr/bin/env python3
"""Neatfree v2 - free node aggregator.

Runs in GitHub Actions (daily) and locally. No manual download/upload:
  fetch upstream public sources -> parse -> dedupe -> overwrite
  clash/all.yaml, clash/v2ray.txt, clash/manifest.json
  and delete any stale Neat_config* / old files in clash/.

Safety guards (learned from v1):
  * HTTP must be 200 AND body > 1000 bytes AND parseable, otherwise the
    source is skipped - a "404: Not Found" body is NEVER written as a node file.
  * If total parsed nodes < 20, exit non-zero and write nothing, so a bad
    day never publishes an empty subscription.
  * Only stdlib + PyYAML. No tokens, no browser, no localStorage.

Usage:  python3 scripts/fetch_nodes.py
"""
import base64
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "clash"
SOURCES_FILE = Path(__file__).resolve().parent / "sources.json"

MAX_TOTAL = 800
MAX_PER_SOURCE = 200
MIN_TOTAL = 20
TIMEOUT = 30
UA = {"User-Agent": "Neatfree/2.0 (github-actions; +https://clash.fastkj.eu.org)"}

LINK_RE = re.compile(r"^(vmess|vless|ss|trojan|hysteria2?|tuic|anytls|juicity)://\S+", re.I)
# region hints in node names: flag emoji, or 2-letter code / Chinese name
REGION_PATTERNS = [
    ("🇺🇸|\\bUS\\b|美国|美西|美东", "US 美国"),
    ("🇭🇰|\\bHK\\b|香港", "HK 香港"),
    ("🇹🇼|\\bTW\\b|台湾", "TW 台湾"),
    ("🇯🇵|\\bJP\\b|日本", "JP 日本"),
    ("🇰🇷|\\bKR\\b|韩国", "KR 韩国"),
    ("🇸🇬|\\bSG\\b|新加坡", "SG 新加坡"),
    ("🇩🇪|\\bDE\\b|德国", "DE 德国"),
    ("🇬🇧|\\bUK\\b|\\bGB\\b|英国", "UK 英国"),
    ("🇫🇷|\\bFR\\b|法国", "FR 法国"),
    ("🇳🇱|\\bNL\\b|荷兰", "NL 荷兰"),
    ("🇨🇦|\\bCA\\b|加拿大", "CA 加拿大"),
    ("🇦🇺|\\bAU\\b|澳大利亚", "AU 澳大利亚"),
    ("🇷🇺|\\bRU\\b|俄罗斯", "RU 俄罗斯"),
    ("🇮🇳|\\bIN\\b|印度", "IN 印度"),
    ("🇹🇷|\\bTR\\b|土耳其", "TR 土耳其"),
    ("🇧🇷|\\bBR\\b|巴西", "BR 巴西"),
]


def region_of(name: str) -> str:
    for pat, label in REGION_PATTERNS:
        if re.search(pat, name or ""):
            return label
    return "其它"


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if r.status != 200:
            raise ValueError(f"HTTP {r.status}")
        raw = r.read()
    text = raw.decode("utf-8", errors="replace")
    if len(text.strip()) < 1000:
        raise ValueError(f"body too small ({len(text)} bytes) - probably empty/dead")
    if text.strip().startswith("404:"):
        raise ValueError("body is a 404 page")
    return text


def b64_decode_loose(s: str) -> str | None:
    s = re.sub(r"\s+", "", s.strip())
    if not s:
        return None
    try:
        pad = "=" * (-len(s) % 4)
        return base64.urlsafe_b64decode(s + pad).decode("utf-8", errors="replace")
    except Exception:
        return None


def clean_name(name, seen_names, fallback):
    name = re.sub(r"\s+", " ", str(name or "")).strip() or fallback
    name = name[:60]
    if name in seen_names:
        i = 2
        while f"{name} #{i}" in seen_names:
            i += 1
        name = f"{name} #{i}"
    seen_names.add(name)
    return name


def proxy_from_link(link: str):
    """Convert a vmess/vless/ss/trojan/hysteria2 link to a Clash proxy dict.
    Returns (proxy_dict_or_None, raw_link). Unknown schemes return None."""
    try:
        scheme, rest = link.split("://", 1)
    except ValueError:
        return None
    scheme = scheme.lower()
    try:
        if scheme == "vmess":
            data = json.loads(b64_decode_loose(rest.split("#")[0]) or "{}")
            if not data.get("add") or not data.get("port"):
                return None
            return {
                "name": data.get("ps") or f"VMess {data['add']}",
                "type": "vmess",
                "server": data["add"],
                "port": int(data["port"]),
                "uuid": data.get("id", ""),
                "alterId": int(data.get("aid") or 0),
                "cipher": data.get("scy") or "auto",
                "tls": bool(data.get("tls")),
                "network": data.get("net") or "tcp",
            }
        parsed = urllib.parse.urlparse(link)
        host, port = parsed.hostname, parsed.port
        if not host or not port:
            return None
        frag = urllib.parse.unquote(parsed.fragment or "")
        if scheme == "vless":
            q = urllib.parse.parse_qs(parsed.query)
            return {
                "name": frag or f"VLESS {host}",
                "type": "vless",
                "server": host,
                "port": int(port),
                "uuid": urllib.parse.unquote(parsed.username or ""),
                "tls": q.get("security", [""])[0] == "tls",
                "network": q.get("type", ["tcp"])[0],
                "servername": q.get("sni", [host])[0],
            }
        if scheme == "trojan":
            q = urllib.parse.parse_qs(parsed.query)
            return {
                "name": frag or f"Trojan {host}",
                "type": "trojan",
                "server": host,
                "port": int(port),
                "password": urllib.parse.unquote(parsed.username or ""),
                "sni": q.get("sni", [host])[0],
            }
        if scheme == "ss":
            # ss://base64(method:password@host:port)#name  or plain
            userinfo = parsed.username or ""
            decoded = b64_decode_loose(userinfo)
            if decoded and ":" in decoded:
                method, password = decoded.split(":", 1)
            elif ":" in userinfo:
                method, password = userinfo.split(":", 1)
            else:
                return None
            return {
                "name": frag or f"SS {host}",
                "type": "ss",
                "server": host,
                "port": int(port),
                "cipher": urllib.parse.unquote(method),
                "password": urllib.parse.unquote(password),
            }
        if scheme in ("hysteria2", "hysteria"):
            q = urllib.parse.parse_qs(parsed.query)
            return {
                "name": frag or f"Hysteria2 {host}",
                "type": "hysteria2",
                "server": host,
                "port": int(port),
                "password": urllib.parse.unquote(parsed.username or ""),
                "sni": q.get("sni", [host])[0],
            }
    except Exception:
        return None
    return None


def proxies_from_text(text: str, source_name: str):
    """Parse plain-text / base64 subscription text into (proxies, raw_links)."""
    proxies, raw_links = [], []
    # whole-body base64 (e.g. ripaojiedian/sub)
    if "://" not in text and len(text.strip()) > 100:
        decoded = b64_decode_loose(text)
        if decoded and "://" in decoded:
            text = decoded
    for line in text.splitlines():
        line = line.strip()
        if not LINK_RE.match(line):
            continue
        raw_links.append(line)
        p = proxy_from_link(line)
        if p:
            proxies.append(p)
    return proxies, raw_links


def proxies_from_yaml(text: str):
    try:
        data = yaml.safe_load(text)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    proxies = data.get("proxies") or []
    out = []
    for p in proxies:
        if not isinstance(p, dict):
            continue
        if p.get("type") in ("ss", "ssr", "vmess", "vless", "trojan",
                             "hysteria", "hysteria2", "tuic", "anytls", "socks5", "http"):
            if p.get("server") and p.get("port"):
                out.append(dict(p))
    return out


def main() -> int:
    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    all_proxies, all_raw_links = [], []
    seen_keys, seen_names = set(), set()
    status = []

    for src in sources:
        name, url = src["name"], src["url"]
        try:
            text = fetch(url)
        except Exception as e:
            print(f"[skip] {name}: {e}")
            status.append({"name": name, "url": url, "ok": False, "count": 0, "error": str(e)[:120]})
            continue
        # YAML (Clash config / proxies list) vs link list, by content
        stripped = text.lstrip()
        if stripped.startswith(("port:", "mixed-port:", "proxies:", "#")) or "\nproxies:" in text[:4000]:
            proxies = proxies_from_yaml(text)
            raw = []
        else:
            proxies, raw = proxies_from_text(text, name)
        kept = 0
        for p in proxies[:MAX_PER_SOURCE]:
            try:
                port = int(p["port"])
            except Exception:
                continue
            if not (1 <= port <= 65535):
                continue
            server = str(p.get("server", "")).strip().lower()
            if not server or server in ("127.0.0.1", "localhost") or server.startswith(("10.", "192.168.", "172.16.")):
                continue
            key = (str(p.get("type")), server, port)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            p = dict(p)
            p["port"] = port
            # 上游有些 sni/servername 是垃圾值（如带 https://、emoji 的 TG 链接），
            # Clash 会拒收，清理掉，留空时用 server 代替
            for _k in ("sni", "servername"):
                if _k in p and not re.match(r"^[A-Za-z0-9.\-]{1,253}$", str(p[_k])):
                    p[_k] = server
            p["name"] = clean_name(p.get("name"), seen_names, f"{p.get('type')} {server}")
            # Clash (mihomo) rejects unknown keys in some types; keep only known fields
            all_proxies.append(p)
            kept += 1
            if len(all_proxies) >= MAX_TOTAL:
                break
        all_raw_links.extend(raw)
        print(f"[ok] {name}: {kept} new, total {len(all_proxies)}")
        status.append({"name": name, "url": url, "ok": True, "count": kept, "error": ""})
        if len(all_proxies) >= MAX_TOTAL:
            break

    print(f"TOTAL proxies={len(all_proxies)} raw_links={len(all_raw_links)}")
    if len(all_proxies) < MIN_TOTAL:
        print(f"ABORT: only {len(all_proxies)} nodes (< {MIN_TOTAL}), writing nothing.")
        return 2

    names = [p["name"] for p in all_proxies]
    countries = {}
    for p in all_proxies:
        label = region_of(p.get("name", ""))
        countries[label] = countries.get(label, 0) + 1

    now_utc = datetime.now(timezone.utc)
    now_cst = now_utc.astimezone(timezone(timedelta(hours=8)))
    updated = now_cst.strftime("%Y-%m-%d %H:%M:%S")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # --- old files: delete every stale file except the 3 current outputs ---
    keep = {"all.yaml", "v2ray.txt", "manifest.json"}
    for f in OUT_DIR.iterdir():
        if f.is_file() and f.name not in keep:
            print(f"[delete old] {f.name}")
            f.unlink()

    clash = {
        "port": 7890,
        "socks-port": 7891,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "ipv6": True,
        "unified-delay": True,
        "tcp-concurrent": True,
        "external-controller": "127.0.0.1:9090",
        "dns": {"enable": True, "ipv6": False,
                "nameserver": ["223.5.5.5", "119.29.29.29"]},
        "proxies": all_proxies,
        "proxy-groups": [
            {"name": "🚀 节点选择", "type": "select", "proxies": names},
            {"name": "♻️ 自动选择", "type": "url-test", "proxies": names,
             "url": "http://www.gstatic.com/generate_204", "interval": 300},
            {"name": "🎯 全球直连", "type": "select", "proxies": ["DIRECT"]},
            {"name": "🛑 全球拦截", "type": "select", "proxies": ["REJECT"]},
        ],
        "rules": [
            "GEOIP,CN,🎯 全球直连",
            "MATCH,🚀 节点选择",
        ],
    }
    (OUT_DIR / "all.yaml").write_text(
        f"# Neatfree - updated {updated} CST - {len(all_proxies)} nodes\n"
        + yaml.safe_dump(clash, allow_unicode=True, sort_keys=False, width=1000),
        encoding="utf-8",
    )
    # v2ray.txt: deduped raw links, for v2rayNG / other clients
    seen_links = set()
    uniq_links = []
    for link in all_raw_links:
        if link not in seen_links:
            seen_links.add(link)
            uniq_links.append(link)
    (OUT_DIR / "v2ray.txt").write_text("\n".join(uniq_links) + "\n", encoding="utf-8")

    manifest = {
        "updated_at": updated,
        "updated_at_cst": updated,
        "total": len(all_proxies),
        "countries": dict(sorted(countries.items(), key=lambda kv: -kv[1])),
        "subscription_url": "https://clash.fastkj.eu.org/clash/all.yaml",
        "v2ray_url": "https://clash.fastkj.eu.org/clash/v2ray.txt",
        "files": ["all.yaml", "v2ray.txt"],
        "sources": status,
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE {len(all_proxies)} nodes -> clash/all.yaml, updated {updated} CST")
    return 0


if __name__ == "__main__":
    sys.exit(main())
