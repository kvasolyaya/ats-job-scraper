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


# ---- additional ATS feeds (public, unauthenticated; added 2026-12-14) ----
import xml.etree.ElementTree as ET

def get_text(url, accept="*/*", data=None, headers=None):
    h = {"User-Agent": UA, "Accept": accept}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h, data=data)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def _strip_ns(tag):
    return tag.split("}", 1)[-1]

def title_wanted(title):
    """Cheap title-only check, used to skip per-job detail calls for irrelevant roles."""
    j = dict(title=title, location="", description="", company="", workplace="")
    b, _ = bucket(j)
    return b != "not_target_role"

def fetch_personio(slug):
    last = None
    for host in (f"{slug}.jobs.personio.de", f"{slug}.jobs.personio.com"):
        try:
            xml = get_text(f"https://{host}/xml?language=en", "application/xml")
            break
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            last = e
    else:
        raise last
    root = ET.fromstring(xml)
    out = []
    for pos in root.iter("position"):
        f = {_strip_ns(c.tag): (c.text or "").strip() for c in pos if len(c) == 0}
        desc = []
        for jd in pos.iter("jobDescription"):
            nm = (jd.findtext("name") or "").strip()
            desc.append(nm + "\n" + html_to_text(jd.findtext("value") or ""))
        out.append(dict(
            title=f.get("name", ""),
            location=f.get("office", ""),
            url=f"https://{host}/job/{f.get('id','')}",
            posted=(f.get("createdAt") or "")[:10],
            workplace=f.get("schedule", ""),
            comp="",
            description="\n\n".join(desc) + ("\nExperience: " + f["yearsOfExperience"] if f.get("yearsOfExperience") else ""),
        ))
    return out

def fetch_recruitee(slug):
    data = get_json(f"https://{slug}.recruitee.com/api/offers/")
    out = []
    for o in data.get("offers", []):
        if o.get("status") not in (None, "published"):
            continue
        locs = [o.get("location", "")] + [l.get("location", "") for l in (o.get("locations") or []) if isinstance(l, dict)]
        sal = o.get("salary") or {}
        comp = f"{sal.get('min','')}-{sal.get('max','')} {sal.get('currency','')}".strip() if sal else ""
        out.append(dict(
            title=o.get("title", ""),
            location=" | ".join(dict.fromkeys(l for l in locs if l)),
            url=o.get("careers_url", ""),
            posted=(o.get("published_at") or o.get("created_at") or "")[:10],
            workplace="Remote" if (o.get("remote") or o.get("on_site") is False and o.get("hybrid") is False) else ("Hybrid" if o.get("hybrid") else ""),
            comp=comp if comp != "-" else "",
            description=html_to_text((o.get("description") or "") + "\n" + (o.get("requirements") or "")),
        ))
    return out

def fetch_teamtailor(slug):
    xml = get_text(f"https://{slug}.teamtailor.com/jobs.rss", "application/rss+xml")
    root = ET.fromstring(xml)
    out = []
    for item in root.iter("item"):
        f = {}
        for c in item:
            f.setdefault(_strip_ns(c.tag), (c.text or "").strip())
        locs = [x.text.strip() for x in item.iter() if _strip_ns(x.tag) in ("city", "country", "name") and x.text and x.text.strip()
                and _strip_ns(x.tag) != "name"]
        out.append(dict(
            title=f.get("title", ""),
            location=", ".join(dict.fromkeys(locs)),
            url=f.get("link", ""),
            posted=_rfc_date(f.get("pubDate", "")),
            workplace=f.get("remoteStatus", ""),
            comp="",
            description=html_to_text(f.get("description", "")),
        ))
    return out

def _rfc_date(s):
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).date().isoformat()
    except Exception:
        return ""

def fetch_smartrecruiters(slug):
    items, off = [], 0
    while True:
        d = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={off}")
        items += d.get("content", [])
        off += 100
        if off >= d.get("totalFound", 0) or not d.get("content"):
            break
        time.sleep(DELAY)
    out = []
    for p in items:
        title = p.get("name", "")
        loc = p.get("location") or {}
        loc_s = ", ".join(x for x in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()) if x)
        desc = ""
        if title_wanted(title):          # detail call only for roles we could want
            try:
                det = get_json(p.get("ref") or f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{p.get('id')}")
                sec = (det.get("jobAd") or {}).get("sections") or {}
                desc = "\n\n".join(html_to_text((v or {}).get("text", "")) for v in sec.values())
                time.sleep(DELAY)
            except Exception:
                pass
        out.append(dict(
            title=title, location=loc_s + (" | Remote" if loc.get("remote") else ""),
            url=f"https://jobs.smartrecruiters.com/{slug}/{p.get('id')}",
            posted=(p.get("releasedDate") or "")[:10],
            workplace="Remote" if loc.get("remote") else "", comp="", description=desc))
    return out

def fetch_breezy(slug):
    data = get_json(f"https://{slug}.breezy.hr/json")
    out = []
    for j in data:
        loc = j.get("location") or {}
        out.append(dict(
            title=j.get("name", ""),
            location=loc.get("name", "") if isinstance(loc, dict) else str(loc),
            url=j.get("url", ""),
            posted=(j.get("published_date") or "")[:10],
            workplace="Remote" if isinstance(loc, dict) and loc.get("is_remote") else "",
            comp=(j.get("salary") or "") if isinstance(j.get("salary"), str) else "",
            description=html_to_text(j.get("description", "")),
        ))
    return out

def fetch_rippling(slug):
    data = get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
    out = []
    for j in data:
        wl = j.get("workLocation") or {}
        url = j.get("url", "")
        desc = ""
        if title_wanted(j.get("name", "")) and j.get("uuid"):
            try:
                det = get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs/{j['uuid']}")
                d = det.get("description")
                desc = html_to_text(d if isinstance(d, str) else " ".join((d or {}).values()))
                time.sleep(DELAY)
            except Exception:
                pass
        out.append(dict(title=j.get("name", ""), location=wl.get("label", "") if isinstance(wl, dict) else str(wl),
                        url=url, posted="", workplace="", comp="", description=desc))
    return out

def fetch_workday(slug):
    """slug = tenant/wdN/site, e.g. acme/wd3/External. Public CXS endpoint behind every Workday career site."""
    tenant, wd, site = slug.split("/")
    base = f"https://{tenant}.{wd}.myworkdayjobs.com"
    out, off = [], 0
    while off < 2000:
        body = json.dumps({"appliedFacets": {}, "limit": 20, "offset": off, "searchText": ""}).encode()
        d = json.loads(get_text(f"{base}/wday/cxs/{tenant}/{site}/jobs", "application/json", body,
                                {"Content-Type": "application/json"}))
        posts = d.get("jobPostings", [])
        for p in posts:
            title = p.get("title", "")
            desc, posted = "", ""
            if title_wanted(title):
                try:
                    det = get_json(f"{base}/wday/cxs/{tenant}/{site}{p.get('externalPath','')}")
                    info = det.get("jobPostingInfo", {})
                    desc, posted = html_to_text(info.get("jobDescription", "")), (info.get("startDate") or "")[:10]
                    time.sleep(DELAY)
                except Exception:
                    pass
            out.append(dict(title=title, location=p.get("locationsText", ""),
                            url=f"{base}/{site}{p.get('externalPath','')}", posted=posted,
                            workplace="", comp="", description=desc))
        off += 20
        if not posts or off >= d.get("total", 0):
            break
        time.sleep(DELAY)
    return out

FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever,
            "ashby": fetch_ashby, "workable": fetch_workable,
            "personio": fetch_personio, "recruitee": fetch_recruitee, "teamtailor": fetch_teamtailor,
            "smartrecruiters": fetch_smartrecruiters, "breezy": fetch_breezy, "rippling": fetch_rippling,
            "workday": fetch_workday}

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
              r"sales enablement|(sales|revenue|business|deal|gtm|go[- ]to[- ]market|commercial|growth) operations (associate|analyst|coordinator|specialist)|growth operations")
ROLE_SUPPORT = RX(r"customer support|support (specialist|agent|representative|associate)|customer care|customer experience (associate|specialist)|"
                  r"customer service|onboarding specialist|implementation specialist")
SUPPORT_TECH = RX(r"engineer|\bit support|\bl[23]\b|level [23]|technical support|helpdesk|help desk|sysadmin")
ROLE_FOUNDERS = RX(r"founders?['’]?s? associate|founder['’]?s office|business associate|strategy (and|&) operations associate")
# 2026-12-17 widening (Olya approved): sales/revenue ops, GTM and growth ops, onboarding/implementation, SDR enablement, partnerships (maybe-only)
ROLE_GTM_OPS = RX(r"\bgtm (operations|ops|analyst|associate|specialist|coordinator)|growth (operations|ops|associate|analyst|specialist|coordinator)|"
                  r"lead[- ]gen(eration)? (operations|ops|analyst|associate)|outbound (operations|ops)")
ROLE_ONBOARD = RX(r"customer onboarding|onboarding (specialist|associate|coordinator|consultant|representative)|implementation (specialist|associate|coordinator|consultant|representative)|"
                  r"customer success (associate|specialist|representative|coordinator)|client onboarding")
ROLE_ENABLE = RX(r"(sdr|bdr|sales) enablement|sales development (operations|enablement|coordinator)|sales (coordinator|support specialist|admin)")
ROLE_PARTNER = RX(r"partnerships? (associate|coordinator|specialist|representative|development rep)|partner development rep|ecosystem (associate|specialist)")
# non-sales families need skills she does not have: SQL, data modelling, Salesforce admin = NO unless the posting says they teach it
TECH_REQ = RX(r"\bsql\b|data model(l)?ing|salesforce admin|salesforce certified|\bdbt\b|\bpython\b")
TECH_TEACH = RX(r"(will teach|we(')?ll teach|training (is )?provided|learn (sql|on the job)|willing to learn|nice to have|a plus|bonus|preferred|not required|no experience)")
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
OTHER_LANG_REQ = RX(r"(fluent|native|proficient|business[- ]level)[^.\n]{0,25}\b(dutch|french|spanish|italian|polish|portuguese|swedish|danish|norwegian|finnish|czech|arabic)\b(?![^.\n]{0,40}(plus|bonus|nice to have|advantage))")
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
NON_EUROPE_ONLY = RX(r",\s*us\b|\bus\)|\b(united states|usa|u\.s\.|us only|indonesia|korea|vietnam|thailand|bangkok|north america|americas|canada|toronto|new york|san francisco|"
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
        elif ROLE_SUPPORT.search(t) and not SUPPORT_TECH.search(t): family, is_sdr = "support", True
        elif ROLE_FOUNDERS.search(t): family, is_sdr = "founders_associate", True
        elif ROLE_GTM_OPS.search(t): family, is_sdr = "gtm_growth", True
        elif ROLE_ONBOARD.search(t): family, is_sdr = "onboarding", True
        elif ROLE_ENABLE.search(t): family, is_sdr = "sdr_enablement", True
        elif ROLE_PARTNER.search(t): family, is_sdr = "partnerships", True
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
    if family in ("bizops", "gtm_growth", "sdr_enablement", "partnerships"):
        for sent in re.split(r"(?<=[.!?\n])", desc):
            if TECH_REQ.search(sent) and re.search(r"experience|proficien|knowledge|skills?|required|must|ability|familiar", sent, re.I) and not TECH_TEACH.search(sent):
                return "required_tech_skills", sent.strip()[:120]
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
        if re.search(r"(hir\w+|candidates?|employees?|team members?|remote|work(ing)?)[^.\n]{0,50}\b(in|across|from|within|throughout)\s+(the\s+)?(europe|emea|eu|uk|germany|anywhere|worldwide)\b|"
                     r"\b(europe|emea|anywhere|worldwide|global)\b[^.\n]{0,40}\bremote\b|work from anywhere|remote[- ](first )?(anywhere|worldwide|global)",
                     where + " " + desc, re.I) and (remote or re.search(r"remote", desc[:3000], re.I)):
            return "location_unclear", "non-Europe location but text says remote in Europe/anywhere (US/CA/UK company?)"
        return "outside_europe", (NON_EUROPE_ONLY.search(where) or NON_EUROPE_ONLY.search(t)).group(0)
    return "location_unclear", loc or "no location"


OFFICE_SIGNAL = RX(r"on-?site|in[- ]office|office presence|(?<!\w)hybrid(?! ways)|days? (a|per|each) week in|\d days? (a week )?in (the |our )?office|in office a minimum|relocat|must (be based|reside|live)|eligible to work|right to work|work authori[sz]ation|legally (authori[sz]ed|allowed|entitled)|authori[sz]ed to work|work permit|visa sponsorship|#li-(onsite|hybrid)")
OK_REGION = RX(r"germany|berlin|emea|europe|global|anywhere|worldwide|remote job")

def remote_check(job):
    """Olya's rule (2026-12-16): remote + nothing in the text about office presence or work-authorization
    wording = Matches. Returns (location_type, remote_check, note)."""
    w = (job.get("workplace") or "").lower(); loc = job.get("location", ""); txt = job.get("description", "")
    if "remote" in w or w == "fully" or re.search(r"\bremote\b", loc, re.I): lt = "Remote"
    elif "hybrid" in w or re.search(r"#li-hybrid|hybrid schedule|hybrid role", txt, re.I): lt = "Hybrid"
    elif w in ("onsite", "on-site") or re.search(r"#li-onsite|on-site role|onsite role", txt, re.I): lt = "On-site"
    else: lt = "Unclear"
    if lt in ("Hybrid", "On-site"): return lt, "Not remote", lt + " role"
    if lt == "Unclear": return lt, "Unclear", "Workplace type not stated"
    m = OFFICE_SIGNAL.search(txt)
    if m: return lt, "Needs check", 'Text: "' + txt[max(0, m.start()-50):m.end()+50].replace("\n", " ").strip() + '"'
    if not OK_REGION.search(loc): return lt, "Needs check", "Remote, but location limited to " + loc[:60] + "; text does not say Europe-wide"
    return lt, "Matches", "Remote; no office or work-authorization wording in the text"

ORDER = ["priority_germany_berlin", "europe_remote", "location_unclear", "gtm_engineer_maybe",
         "commission_only", "europe_onsite_other", "german_or_dach", "other_language_required", "too_experienced", "required_tech_skills", "excluded_industry",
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
    ap.add_argument("--ats", default=",".join(FETCHERS))
    ap.add_argument("--max-years", type=int, default=4, help="skip SDR/BDR postings asking more years than this")
    ap.add_argument("--state", default=os.path.join(HERE, "state", "emitted-urls.txt"),
                    help="URLs already written in earlier runs; only new ones are written (empty file = first run)")
    ap.add_argument("--chunk", type=int, default=-1, help="with --discover: only probe names [chunk*size, (chunk+1)*size)")
    ap.add_argument("--chunk-size", type=int, default=50)
    ap.add_argument("--discover", default="", help="CSV/txt of company names: probe slugs on the 4 ATS, write discovered-companies.csv, exit")
    ap.add_argument("--days", type=int, default=0,
                    help="only keep jobs posted in the last N days (0 = all). Jobs with no posted date are kept.")
    ap.add_argument("--weekly", action="store_true",
                    help="weekly open list: every currently open fitting job, ignoring the emitted-URL state; state is not changed")
    a = ap.parse_args()

    global MAX_YEARS
    MAX_YEARS = a.max_years
    global DISCOVER_ATS
    DISCOVER_ATS = [x.strip() for x in a.ats.split(",") if x.strip() in FETCHERS]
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
            j["location_type"], j["remote_check"], j["remote_note"] = remote_check(j)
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
    fresh = rows if a.weekly else [r for r in rows if r["url"].rstrip("/") not in emitted]
    rows_all = rows
    rows = fresh
    os.makedirs(os.path.dirname(a.state) or ".", exist_ok=True)
    if not a.weekly:
        with open(a.state, "a", encoding="utf-8") as f:
            for r in rows:
                if r["bucket"] in WRITE:
                    f.write(r["url"].rstrip("/") + "\n")

    os.makedirs(a.out, exist_ok=True)
    today = dt.date.today().isoformat()
    out_csv = os.path.join(a.out, f"weekly-open-{today}.csv" if a.weekly else f"ats-jobs-{today}.csv")
    cols = ["bucket", "bucket_reason", "role_family", "seen_before", "company", "title", "location", "location_type", "remote_check", "remote_note", "workplace",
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
    with open(os.path.join(a.out, f"weekly-summary-{today}.md" if a.weekly else f"summary-{today}.md"), "w", encoding="utf-8") as f:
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

DISCOVER_ATS = ["greenhouse", "ashby", "lever", "workable"]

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
            for ats in DISCOVER_ATS:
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
