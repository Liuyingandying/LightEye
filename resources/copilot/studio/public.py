"""Bounded discovery of public references. Content is inert, never executed."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import re
from urllib.parse import quote, urlencode, urlsplit
from .prescription import digest, decode, parse_zmx, read_seq, spherical

HOSTS = {
    "api.github.com",
    "raw.githubusercontent.com",
    "api.openalex.org",
    "patents.google.com",
    "api.crossref.org",
    "optiland.readthedocs.io",
    "optics.ansys.com",
    "ray-optics.readthedocs.io",
}


def get(url, params=None, limit=4000000):
    import requests

    p = urlsplit(url)
    if p.scheme != "https" or p.netloc not in HOSTS or "\\" in url:
        raise ValueError("Unsupported public host")
    with requests.Session() as session:
        session.proxies.update(requests.utils.get_environ_proxies(url))
        session.trust_env = False  # do not add credentials from netrc
        with session.get(
            url,
            params=params,
            timeout=(5, 12),
            stream=True,
            allow_redirects=False,
            headers={"User-Agent": "ODA-ReferenceSearch/2.3"},
        ) as r:
            if r.status_code != 200:
                raise ValueError(f"{p.hostname} HTTP {r.status_code}")
            b = bytearray()
            for chunk in r.iter_content(65536):
                b.extend(chunk)
                if len(b) > limit:
                    raise ValueError("Response too large")
            return bytes(b)


def text(v):
    return " ".join(unescape(re.sub("<[^>]*>", " ", str(v or ""))).split())[:320]


def search(q, limit=5, repos=(), offline=False):
    if (
        not q
        or len(q) > 200
        or re.search(r"(?i)(?:[a-z]:[\\/]|@|https?://|api[_-]?key|bearer |sk-[a-z0-9]{10})", q)
    ):
        raise ValueError("Use non-identifying optical keywords only")
    limit = max(1, min(12, limit))
    results, errors = [], {}

    def lookup(name):
        try:
            if name == "papers":
                data = json.loads(
                    get(
                        "https://api.openalex.org/works",
                        {
                            "search": q,
                            "per-page": limit,
                            "select": "title,publication_year,doi,id,open_access",
                        },
                    )
                )
                return [
                    dict(
                        kind=name,
                        title=text(i["title"]),
                        url=i.get("doi") or i["id"],
                        year=i.get("publication_year"),
                        open_access=i.get("open_access", {}).get("oa_url"),
                    )
                    for i in data["results"]
                ]
            if name == "patents":
                data = json.loads(
                    get(
                        "https://patents.google.com/xhr/query",
                        {"url": urlencode({"q": q}), "exp": ""},
                    )
                )
                return [
                    dict(
                        kind=name,
                        title=text(t["patent"]["title"]),
                        url="https://patents.google.com/" + t["id"],
                        abstract=text(t["patent"].get("snippet")),
                    )
                    for t in data["results"]["cluster"][0]["result"][:limit]
                ]
            if name == "code":
                data = json.loads(
                    get("https://api.github.com/search/repositories", {"q": q, "per_page": limit})
                )
                return [
                    dict(
                        kind=name,
                        title=t["full_name"],
                        url=t["html_url"],
                        description=text(t.get("description")),
                        license=(t.get("license") or {}).get("spdx_id"),
                    )
                    for t in data["items"]
                ]
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or ".." in name:
                raise ValueError("Invalid repository")
            data = json.loads(
                get(
                    "https://api.github.com/repos/" + name + "/git/trees/HEAD",
                    {"recursive": "1"},
                    12000000,
                )
            )
            regex = re.compile(r"\.(zmx|seq|roa|json|ipynb|agf|rst|md)$", re.I)
            return [
                dict(
                    kind="example",
                    title=name + "/" + i["path"],
                    revision=data["sha"],
                    url="https://raw.githubusercontent.com/"
                    + name
                    + "/"
                    + data["sha"]
                    + "/"
                    + quote(i["path"]),
                    license_url="https://github.com/" + name + "/tree/" + data["sha"],
                )
                for i in sorted(
                    data["tree"],
                    key=lambda x: (
                        not x["path"].lower().endswith((".seq", ".zmx")),
                        len(x["path"]),
                    ),
                )
                if i["type"] == "blob"
                and regex.search(i["path"])
                and any(k in i["path"].lower() for k in q.lower().split() if len(k) > 2)
            ][:limit]
        except Exception as e:
            errors[name] = str(e)[:100] if isinstance(e, ValueError) else type(e).__name__
            return []

    channels = ["papers", "patents", "code", *list(dict.fromkeys(repos))[:5]]
    if not offline:
        with ThreadPoolExecutor(max_workers=5) as ex:
            for batch in ex.map(lookup, channels):
                results.extend(batch)
    for item in results:
        item["matched_terms"] = [
            k
            for k in q.lower().split()
            if k in (item["title"] + " " + item.get("abstract", "")).lower()
        ]
    return dict(
        query=q,
        utc=datetime.now(timezone.utc).isoformat(),
        untrusted_external_data=True,
        status="offline"
        if offline
        else "partial"
        if errors and results
        else "ok"
        if results
        else "unavailable"
        if errors
        else "empty",
        results=sorted(results, key=lambda r: -len(r["matched_terms"])),
        errors=errors,
        fallback="library + paraxial proposals",
        rights="Check terms and patent jurisdiction before use or redistribution",
    )


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cell = None
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.buf = []
        elif tag in ("td", "th"):
            self.cell = []

    def handle_data(self, v):
        if self.cell is not None:
            self.cell.append(v)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.buf.append(text(" ".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.buf and len(self.rows) < 800:
            self.rows.append(self.buf[:24])


def recover(url):
    b = get(url)
    suffix = urlsplit(url).path.lower()
    r = dict(
        url=url,
        sha256=digest(b),
        utc=datetime.now(timezone.utc).isoformat(),
        untrusted_external_data=True,
        raw_size=len(b),
        license="check original source",
        status="review",
    )
    if suffix.endswith(".seq"):
        r.update(prescription=read_seq(b), status="normalized_spherical_seq")
    elif suffix.endswith(".zmx"):
        r.update(prescription=parse_zmx(b), status="sequential_summary_only")
        try:
            r.update(pilot=spherical(b), status="spherical_subset")
        except ValueError:
            pass
    elif suffix.endswith(".json"):
        r.update(source_data=json.loads(b))
    else:
        parser = Tables()
        parser.feed(decode(b))
        r["table_rows"] = parser.rows
        r["review"] = (
            "Validate unit, signs, materials, stop and configuration before reconstructing a candidate"
        )
    return r
