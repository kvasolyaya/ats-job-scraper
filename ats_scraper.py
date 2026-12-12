#!/usr/bin/env python3
"""
ATS job scraper for Olya's search: Greenhouse, Lever, Ashby, Workable.

Uses only the public, unauthenticated job-board endpoints each ATS offers
for embedding career pages. No logins, no HTML scraping, 1.5 s between calls.

It sorts jobs into filter buckets. It does NOT decide apply/maybe/skip:
that call is made afterwards with the vet-job-posting rules.

Usage:
  python3 ats_scraper.py                      # reads companies.csv next to this file
  python3 ats_scraper.py --companies my.csv --out out/ --seen ../job-alerts/seen-jobs.csv

Python 3.8+, standard library only.
"""
import argparse, csv, datetime as dt, html, json, os, re, sys, time
import urllib.request, urllib.error

UA = "Mozilla/5.0 (compatible; personal-job-search-script/1.0)"
DELAY = 1.5
HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- fetching

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))

def html_to_text(s):
    if not s:
        return ""
    s = html.unescape(s)                      # Greenhouse double-escapes content
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()

def ms_to_date(ms):
    try:
        return dt.datetime.utcfromtimestamp(int(ms) / 1000).date().isoformat()
    except Exception:
        return ""

def fetch_greenhouse(slug):
    last = None
    for host in ("boards-api.greenhouse.io", "boards-api.eu.greenhouse.io"):
        try:
            data = get_json(f"https://{host}/v1/boards/{slug}/jobs?content=true")
            break
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            last = e
            time.sleep(DELAY)
    else:
        raise last
    out = []
    for j in data.get("jobs", []):
        locs = [j.get("location", {}).get("name", "")] + [o.get("name", "") for o in j.get("offices", []) or []]
        out.append(dict(
            title=j.get("title", ""),
            location=" | ".join(dict.fromkeys(l for l in locs if l)),
            url=j.get("absolute_url", ""),
            posted=(j.get("first_published") or j.get("updated_at") or "")[:10],
            workplace="",
            comp="",
            description=html_to_text(j.get("content", "")),
        ))
    return out

def fetch_lever(slug):
    last = None
    for host in ("api.lever.co", "api.eu.lever.co"):
        try:
            data = get_json(f"https://{host}/v0/postings/{slug}?mode=json")
            if data:
                break
        except urllib.error.HTTPError as e:
            last = e
        time.sleep(DELAY)
    else:
        if last:
            raise last
        data = []
    out = []
    for p in data:
        cat = p.get("categories", {}) or {}
        locs = [cat.get("location", "")] + (cat.get("allLocations") or [])
        parts = [p.get("descriptionPlain", "")]
        for l in p.get("lists", []) or []:
            parts.append(l.get("text", "") + "\n" + html_to_text(l.get("content", "")))
        parts.append(p.get("additionalPlain", ""))
        sr = p.get("salaryRange") or {}
        comp = f"{sr.get('min','')}-{sr.get('max','')} {sr.get('currency','')} {sr.get('interval','')}".strip() if sr else ""
        out.append(dict(
            title=p.get("text", ""),
            location=" | ".join(dict.fromkeys(l for l in locs if l)),
            url=p.get("hostedUrl", ""),
            posted=ms_to_date(p.get("createdAt")),
            workplace=p.get("workplaceType", "") or "",
            comp=comp if comp != "-" else "",
            description="\n\n".join(x for x in parts if x).strip(),
        ))
    return out

def fetch_ashby(slug):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", []) or []]
        comp = (j.get("compensation") or {}).get("compensationTierSummary", "") or ""
        out.append(dict(
            title=j.get("title", ""),
            location=" | ".join(dict.fromkeys(l for l in locs if l)),
            url=j.get("jobUrl", ""),
            posted=(j.get("publishedAt") or "")[:10],
            workplace=j.get("workplaceType") or ("Remote" if j.get("isRemote") else ""),
            comp=comp,
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
        ))
    return out

def fetch_workable(slug):
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    out = []
    for j in data.get("jobs", []):
        locs = []
        for l in j.get("locations") or []:
            locs.append(", ".join(x for x in (l.get("city"), l.get("region"), l.get("country")) if x))
        if not locs:
            locs.append(", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x))
        out.append(dict(
            title=j.get("title", ""),
            location=" | ".join(dict.fromkeys(l for l in locs if l)),
            url=j.get("url") or j.get("shortlink") or "",
            posted=(j.get("published_on") or j.get("created_at") or "")[:10],
            workplace="Remote" if j.get("telecommuting") else "",
            comp="",
            description=html_to_text(j.get("description", "")),
        ))
    return out

FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever,
            "ashby": fetch_ashby, "workable": fetch_workable}

# ---------------------------------------------------------------- filters

RX = lambda p: re.compile(p, re.I)

ROLE_SDR = RX(r"\b(sdr|bdr|adr)\b|sales development|business development rep|business development associate|"
              r"account development rep|outbound (sales|rep)|lead generation (rep|specialist)|pipeline (generation|development)|"
              r"market development rep")
ROLE_GTM = RX(r"\bgtm engineer|go[- ]to[- ]market engineer|growth engineer|revenue engineer|gtm automation|outbound engineer")
ROLE_TOO_SENIOR = RX(r"\b(team lead|manager|director|head of|vp|vice president|chief|account executive)\b")

# Olya 2026-12-11: junior AE / CS titles are fine (senior ones are not)
JUNIOR_AECS = RX(r"\b(junior|jr\.?|associate|entry[- ]level|graduate|trainee)\b.*\b(account executive|sales executive|customer success|csm|account development)\b|"
                 r"\b(account executive|sales executive|customer success)\b.*\b(junior|jr\.?|associate|entry[- ]level)\b")
# 2026-12-12 scope widening (Olya): other roles her experience transfers to. Customer success, AE and BDM only when junior.
ROLE_OPS = RX(r"business operations|\bbizops\b|sales operations|revenue operations|\brevops\b|gtm operations|go[- ]to[- ]market operations|"
              r"sales enablement|operations (associate|analyst|coordinator|specialist)|growth operations")
ROLE_SUPPORT = RX(r"customer support|support (specialist|agent|representative|associate|engineer)|customer care|customer experience (associate|specialist)|"
                  r"technical support|customer service|onboarding specialist|implementation specialist")
ROLE_FOUNDERS = RX(r"founders?['’]?s? associate|founder['’]?s office|business associate|strategy (and|&) operations associate")
ROLE_BDM = RX(r"business development (manager|executive|associate)|sales executive")
SENIOR_WORDS = RX(r"\b(senior|sr\.?|lead|head|director|vp|principal|staff|chief|manager)\b")
JUNIOR_WORDS = RX(r"\b(junior|jr\.?|associate|entry[- ]level|graduate|trainee)\b")
EXCLUDED_COMPANIES = {"watershed", "moss", "huzzle", "jobgether"}   # huzzle/jobgether = staffing marketplaces, not product companies
MANAGER_TITLE = RX(r"\b(team lead|lead of|manager|head|director|vp|principal|staff|account executive|\bae\b|customer success|csm|account manager|partnership|recruit|marketing)\b")
YEARS = re.compile(r"(\d{1,2})\s*(?:\+|-\s*\d{1,2})?\s*(?:or more\s*)?years?", re.I)
MAX_YEARS = 4   # Olya's cap for SDR/BDR postings (set via --max-years)

def min_years_required(desc):
    """Smallest 'N years' figure found near the word experience; None if none found."""
    found = []
    for m in YEARS.finditer(desc):
        ctx = desc[max(0, m.start() - 80): m.end() + 80].lower()
        if "experience" in ctx or "background" in ctx or "track record" in ctx:
            found.append(int(m.group(1)))
    return min(found) if found else None
INDUSTRY = RX(r"\bi-?gaming\b|\bcasino|\bsports?book|\bbetting\b|\bgambling\b|\bcrypto|\bblockchain\b|\bweb3\b|"
              r"\bdefi\b|\bnft\b|affiliate (marketing|network|program|manager)")

GERMAN_TITLE = RX(r"german|deutsch|\bdach\b|\(m/w/d\)|\bm/w/d\b")
OTHER_LANG_TITLE = RX(r"\b(dutch|french|spanish|italian|polish|portuguese|swedish|danish|norwegian|finnish|czech|nordic|benelux)[- ]?(speaking|speaker|native)|\((dutch|french|spanish|italian|polish|portuguese)\)")
OTHER_LANG_REQ = RX(r"(fluent|native|proficient|business[- ]level)[^.\n]{0,25}\b(dutch|french|spanish|italian|polish|portuguese|swedish|danish|norwegian|finnish|czech|russian|arabic)\b(?![^.\n]{0,40}(plus|bonus|nice to have|advantage))")
GERMAN_REQ = RX(r"(fluent|native|business[- ]fluent|excellent|proficien\w*|strong|full professional)[^.\n]{0,40}\bgerman\b|"
                r"\bgerman\b[^.\n]{0,40}\b(required|is a must|mandatory|essential|c1|c2|native|fluent)|"
                r"deutschkenntnisse|flie(ß|ss)end(e|es)? deutsch|\bdach (market|region|territory)")
NICE_TO_HAVE = RX(r"\b(plus|bonus|nice[- ]to[- ]have|advantage|advantageous|beneficial|preferred|desirable|not required)\b")
GERMAN_WORDS = RX(r"\b(und|wir|die|der|für|mit|sind|deine|unsere|Aufgaben|Erfahrung)\b")

COMMISSION_ONLY = RX(r"commission[- ]only|commission[- ]based only|no base (salary|pay)|100\s?% commission|"
                     r"purely commission|only commission|unpaid|equity[- ]only")

EUROPE = RX(r"\b(europe|european|emea|\beu\b|cet|cest|uk|united kingdom|ireland|germany|deutschland|berlin|munich|hamburg|"
            r"france|paris|spain|madrid|barcelona|portugal|lisbon|netherlands|amsterdam|belgium|brussels|poland|warsaw|"
            r"czech|prague|austria|vienna|switzerland|zurich|italy|milan|sweden|stockholm|denmark|copenhagen|norway|oslo|"
            r"finland|helsinki|estonia|tallinn|latvia|lithuania|romania|bulgaria|greece|croatia|hungary|ukraine|kyiv|"
            r"london|manchester|edinburgh|dublin|lviv|serbia|slovakia|slovenia|luxembourg|cyprus|malta)\b")
GERMANY = RX(r"\b(germany|deutschland|berlin)\b")
REMOTE = RX(r"\bremote\b|work from anywhere|distributed|home[- ]based")
NON_EUROPE_ONLY = RX(r"\b(united states|usa|u\.s\.|us only|north america|americas|canada|toronto|new york|san francisco|"
                     r"austin|chicago|boston|seattle|latam|brazil|mexico|apac|singapore|sydney|australia|india|bangalore|"
                     r"japan|tokyo|dubai|uae|israel|tel aviv|south africa|philippines|s[aã]o paulo|bogot[aá]|buenos aires|mumbai|manila)\b")

def bucket(job):
    """Return (bucket, reason). Buckets, in priority order of checks:
    excluded_company, excluded_industry, commission_only, german_or_dach,
    not_target_role, gtm_engineer_maybe, then location buckets for SDR/BDR roles:
    priority_germany_berlin, europe_remote, location_unclear, outside_europe."""
    t, loc, desc = job["title"], job["location"], job["description"]
    co = job["company"].strip().lower()
    head = desc[:4000]

    if co in EXCLUDED_COMPANIES:
        return "excluded_company", co
    is_junior_aecs = bool(JUNIOR_AECS.search(t)) and not re.search(r"\b(senior|sr\.?|lead|head|director|vp|principal)\b", t, re.I)
    is_sdr = is_junior_aecs or bool(ROLE_SDR.search(t)) and not ROLE_TOO_SENIOR.search(t.replace("Business Development Rep", "")) \
        and not MANAGER_TITLE.search(t.replace("Business Development Rep", ""))
    is_gtm = bool(ROLE_GTM.search(t))
    family = "sdr_bdr" if is_sdr else ""
    if is_junior_aecs:
        family = "junior_ae_cs"
    elif not is_sdr and not SENIOR_WORDS.search(t):
        if ROLE_OPS.search(t): family, is_sdr = "bizops", True
        elif ROLE_SUPPORT.search(t): family, is_sdr = "support", True
        elif ROLE_FOUNDERS.search(t): family, is_sdr = "founders_associate", True
    if not is_sdr and ROLE_BDM.search(t) and JUNIOR_WORDS.search(t) and not re.search(r"\b(senior|sr\.?|lead|head|director|vp|principal|chief)\b", t, re.I):
        family, is_sdr = "junior_bdm", True
    job["role_family"] = family
    if not (is_sdr or is_gtm):
        return "not_target_role", ""
    m = INDUSTRY.search(t + " " + desc)
    if m:
        return "excluded_industry", m.group(0)
    m = COMMISSION_ONLY.search(desc)
    if m:
        return "commission_only", m.group(0)
    m = GERMAN_TITLE.search(t)
    if m:
        return "german_or_dach", "title: " + m.group(0)
    for sent in re.split(r"(?<=[.!?\n])", desc):
        m = GERMAN_REQ.search(sent)
        if m and not NICE_TO_HAVE.search(sent):
            return "german_or_dach", sent.strip()[:120]
    m = OTHER_LANG_TITLE.search(t)
    if m:
        return "other_language_required", "title: " + m.group(0)
    m = OTHER_LANG_REQ.search(desc)
    if m:
        return "other_language_required", m.group(0)
    if len(GERMAN_WORDS.findall(head)) > 25:
        return "german_or_dach", "posting written in German"
    if is_sdr:  # any role family: cap years asked
        y = min_years_required(desc)
        if y is not None and y > MAX_YEARS:
            return "too_experienced", f"asks {y}+ years"
    if is_gtm and not is_sdr:
        return "gtm_engineer_maybe", "GTM engineer title"

    where = f"{loc} {job.get('workplace','')}"
    remote = bool(REMOTE.search(where)) or bool(REMOTE.search(t))
    if GERMANY.search(where) or GERMANY.search(t):
        return "priority_germany_berlin", (GERMANY.search(where) or GERMANY.search(t)).group(0)
    if EUROPE.search(where) or EUROPE.search(t):
        return ("europe_remote" if remote else "europe_onsite_other"), (EUROPE.search(where) or EUROPE.search(t)).group(0)
    if NON_EUROPE_ONLY.search(where) or NON_EUROPE_ONLY.search(t):
        # Location field says outside Europe; rescue if description says Europe hires are fine
        if remote and re.search(r"(remote|hire|based)[^.\n]{0,60}\b(europe|emea)\b", desc, re.I):
            return "location_unclear", "non-Europe location but text mentions Europe"
        return "outside_europe", (NON_EUROPE_ONLY.search(where) or NON_EUROPE_ONLY.search(t)).group(0)
    return "location_unclear", loc or "no location"

ORDER = ["priority_germany_berlin", "europe_remote", "location_unclear", "gtm_engineer_maybe",
         "commission_only", "europe_onsite_other", "german_or_dach", "other_language_required", "too_experienced", "excluded_industry",
         "excluded_company", "outside_europe", "not_target_role"]
WRITE = set(ORDER) - {"not_target_role", "commission_only"}   # commission-only is a hard no for any role (Olya 2026-12-12): counted, never written   # irrelevant titles are counted, not written

# ---------------------------------------------------------------- main

def load_seen(path):
    urls, pairs = set(), set()
    if path and os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for k in ("posting_url", "source_url"):
                    if r.get(k):
                        urls.add(r[k].strip().rstrip("/"))
                pairs.add(((r.get("company") or "").lower().strip(), (r.get("title") or "").lower().strip()))
    return urls, pairs

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--companies", default=os.path.join(HERE, "companies.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--seen", default=os.path.join(HERE, "..", "job-alerts", "seen-jobs.csv"))
    ap.add_argument("--ats", default="greenhouse,lever,ashby,workable")
    ap.add_argument("--max-years", type=int, default=4, help="skip SDR/BDR postings asking more years than this")
    ap.add_argument("--state", default=os.path.join(HERE, "state", "emitted-urls.txt"),
                    help="URLs already written in earlier runs; only new ones are written (empty file = first run)")
    ap.add_argument("--chunk", type=int, default=-1, help="with --discover: only probe names [chunk*size, (chunk+1)*size)")
    ap.add_argument("--chunk-size", type=int, default=50)
    ap.add_argument("--discover", default="", help="CSV/txt of company names: probe slugs on the 4 ATS, write discovered-companies.csv, exit")
    ap.add_argument("--days", type=int, default=0,
                    help="only keep jobs posted in the last N days (0 = all). Jobs with no posted date are kept.")
    a = ap.parse_args()

    global MAX_YEARS
    MAX_YEARS = a.max_years
    if a.discover:
        return discover(a.discover, a.out, a.chunk, a.chunk_size)
    wanted = {x.strip() for x in a.ats.split(",")}
    seen_urls, seen_pairs = load_seen(a.seen)
    rows, errors = [], []
    with open(a.companies, newline="", encoding="utf-8") as f:
        companies = [r for r in csv.DictReader(f) if r.get("ats", "").strip().lower() in wanted]

    for c in companies:
        ats, slug, name = c["ats"].strip().lower(), c["slug"].strip(), c["company"].strip()
        try:
            jobs = FETCHERS[ats](slug)
            print(f"{name:25} {ats:10} {len(jobs):4} jobs", file=sys.stderr)
        except Exception as e:
            errors.append((name, ats, slug, repr(e)))
            print(f"{name:25} {ats:10} ERROR {e}", file=sys.stderr)
            jobs = []
        for j in jobs:
            j.update(company=name, ats=ats)
            b, why = bucket(j)
            j["bucket"], j["bucket_reason"] = b, why
            j["seen_before"] = "yes" if (j["url"].rstrip("/") in seen_urls or
                                        (name.lower(), j["title"].lower()) in seen_pairs) else ""
            rows.append(j)
        time.sleep(DELAY)

    if a.days:
        cutoff = (dt.date.today() - dt.timedelta(days=a.days)).isoformat()
        rows = [r for r in rows if not r["posted"] or r["posted"] >= cutoff]

    emitted = set()
    if os.path.exists(a.state):
        emitted = {l.strip() for l in open(a.state, encoding="utf-8") if l.strip()}
    fresh = [r for r in rows if r["url"].rstrip("/") not in emitted]
    rows_all = rows
    rows = fresh
    os.makedirs(os.path.dirname(a.state) or ".", exist_ok=True)
    with open(a.state, "a", encoding="utf-8") as f:
        for r in rows:
            if r["bucket"] in WRITE:
                f.write(r["url"].rstrip("/") + "\n")

    os.makedirs(a.out, exist_ok=True)
    today = dt.date.today().isoformat()
    out_csv = os.path.join(a.out, f"ats-jobs-{today}.csv")
    cols = ["bucket", "bucket_reason", "role_family", "seen_before", "company", "title", "location", "workplace",
            "comp", "url", "ats", "posted", "description"]
    keep = sorted((r for r in rows if r["bucket"] in WRITE),
                  key=lambda r: (ORDER.index(r["bucket"]), r["seen_before"], r["company"].lower()))
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(keep)

    counts = {b: sum(1 for r in rows if r["bucket"] == b) for b in ORDER}
    new = {b: sum(1 for r in rows if r["bucket"] == b and not r["seen_before"]) for b in ORDER}
    lines = [f"# ATS scrape {today}", "",
             f"Companies: {len(companies)} ({len(errors)} failed). Jobs fetched: {len(rows_all)}; new since last run: {len(rows)}.", "",
             "| bucket | total | new |", "|---|---|---|"]
    lines += [f"| {b} | {counts[b]} | {new[b]} |" for b in ORDER]
    if errors:
        lines += ["", "## Failed boards"] + [f"- {n} ({a_}/{s}): {e}" for n, a_, s, e in errors]
    summary = "\n".join(lines) + "\n"
    with open(os.path.join(a.out, f"summary-{today}.md"), "w", encoding="utf-8") as f:
        f.write(summary)
    print(summary)
    print(f"Wrote {len(keep)} rows to {out_csv}")

def slug_variants(name):
    n = re.sub(r"\(.*?\)", "", name).lower()
    n = re.sub(r"[^a-z0-9 .&-]", "", n)
    words = [w for w in re.split(r"[ .&-]+", n) if w and w not in {"gmbh", "inc", "ltd", "ag", "se", "llc", "ai", "labs", "the", "group", "global"}] or n.split()
    out = ["".join(words), "-".join(words), words[0] if words else ""]
    out.append("".join(w for w in re.split(r"[ .&-]+", n) if w))
    out.append("-".join(w for w in re.split(r"[ .&-]+", n) if w))
    seen, res = set(), []
    for v in out:
        if v and len(v) > 2 and v not in seen:
            seen.add(v); res.append(v)
    return res

def discover(path, outdir, chunk=-1, size=50):
    """For each company name, try the public job-board feed of each ATS under a few slug guesses."""
    names = []
    with open(path, newline="", encoding="utf-8") as f:
        for line in f:
            line = line.strip().split(",")[0].strip().strip('"')
            if line and line.lower() != "company":
                names.append(line)
    names = list(dict.fromkeys(names))
    if chunk >= 0:
        names = names[chunk * size:(chunk + 1) * size]
    found = []
    for i, name in enumerate(names, 1):
        hit = False
        for slug in slug_variants(name):
            for ats in ("greenhouse", "ashby", "lever", "workable"):
                try:
                    jobs = FETCHERS[ats](slug)
                except Exception:
                    jobs = None
                time.sleep(0.4)
                if jobs:
                    sample = jobs[0]["title"] + " | " + jobs[0]["location"]
                    found.append(dict(company=name, ats=ats, slug=slug, note=f"discovered {dt.date.today()}; {len(jobs)} jobs; sample: {sample}"))
                    print(f"[{i}/{len(names)}] {name}: {ats}/{slug} ({len(jobs)} jobs)", file=sys.stderr)
                    hit = True
                    break
            if hit:
                break
        if not hit:
            print(f"[{i}/{len(names)}] {name}: not found", file=sys.stderr)
    os.makedirs(os.path.join(outdir, "discovered") if chunk >= 0 else outdir, exist_ok=True)
    fname = "discovered-companies.csv" if chunk < 0 else f"discovered-chunk-{chunk:02d}.csv"
    with open(os.path.join(outdir, "discovered", fname) if chunk >= 0 else os.path.join(outdir, fname), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "ats", "slug", "note"])
        w.writeheader(); w.writerows(found)
    print(f"Discovered {len(found)} of {len(names)}")

if __name__ == "__main__":
    main()
