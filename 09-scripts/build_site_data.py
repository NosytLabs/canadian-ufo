#!/usr/bin/env python3
"""Build site/data/*.json from the local archive (PDFs + LAC index)."""
import json, os, re, glob, shutil, datetime, subprocess, sys, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
DATA = os.path.join(SITE, "data")
THUMBS = os.path.join(SITE, "assets", "thumbs")
os.makedirs(DATA, exist_ok=True)
os.makedirs(THUMBS, exist_ok=True)

LAC_DETAIL = ("https://www.collectionscanada.gc.ca/databases/ufo/001057-119.01-e.php"
              "?&isn_id_nbr={isn}&page_id_nbr={page}&record_id={rid}&interval=50")
LAC_BROWSE = ("https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php"
              "?q7={grp}&interval=50&sk=0")
FUND = {
    "Department of National Defence": ("13019", "DND"),
    "Department of Transport": ("37061", "TRANSPORT"),
    "National Research Council": ("1017", "NRC"),
    "Royal Canadian Mounted Police": ("37024", "RCMP"),
}

def w(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote", path, os.path.getsize(path), "bytes")

# NOTE: "file" paths are absolute from the served root, because the site is served
# from the project root with the site living in site/ (python3 -m http.server 8811
# run from ~/canadian-ufo-research). Serving site/ on its own will 404 the PDFs.

# ---------------------------------------------------------------- LAC index
# data/lac_full.json is the wide index from 09-scripts/scrape_lac_matrix.py: the
# union of 59 distinct queries against the LAC browse interface, 1,510 rows.
#
# There is deliberately no fallback to an older, smaller scrape. It used to fall
# back to data/lac_records.json -- 207 rows, one query per record group, which is
# what LAC's 50-row-per-query cap returns. A missing real index therefore used to
# publish 207 records as if they were the collection, and nothing printed a
# warning. 207 is a page cap, not a count, and the difference is the whole point
# of the site. Refuse to build instead.
_lac_path = os.path.join(ROOT, "data", "lac_full.json")
if not os.path.exists(_lac_path):
    raise SystemExit(
        "build_site_data: %s is missing. Run 09-scripts/scrape_lac_matrix.py to\n"
        "rebuild it -- 59 queries, union of the results. There is no fallback to a\n"
        "smaller scrape: publishing one would understate the collection silently."
        % os.path.relpath(_lac_path, ROOT))
lac = json.load(open(_lac_path))
print("LAC index source:", os.path.basename(_lac_path), "->", len(lac), "descriptions")
for r in lac:
    isn = r.get("isn") or FUND.get(r["record_group"], ("", ""))[0]
    r["url"] = LAC_DETAIL.format(isn=isn, page=r["page"], rid=r["rid"])
    r["browse"] = LAC_BROWSE.format(grp=r["record_group"].replace(" ", "+"))
    r["abbr"] = FUND.get(r["record_group"], (isn, "OTHER"))[1]
    r["num"] = int(isn) if str(isn).isdigit() else 0
w(os.path.join(DATA, "lac.json"), lac)

# ------------------------------------------------- lac_stats.json
# One file, one meaning. This used to be two files in data/ written by the
# scrapers -- lac_summary.json and lac_counts.json -- and generate_pages.py
# asserted archive.html's prose against the second one while the first said
# something different. The summary drifted out of date (it still reported
# with_title: 199 from before the second title pass) and the two were easy to
# read as competing totals for the same question. Both are gone; the numbers
# the prose depends on are computed here, from the rows actually being served.
#
# The distinction that caused the confusion, stated once:
#   single_group_query_caps -- how many rows ONE record-group query returns.
#     LAC browse stops at 50 per query and its sk paging repeats the last page,
#     so these are page caps, not totals. They sum to 206, which is the number
#     archive.html quotes as the size of a single sweep.
#   by_group -- the union of all 59 queries, so the real per-group totals.
def _tally(rows, key):
    out = {}
    for r in rows:
        out[r.get(key) or "Unattributed"] = out.get(r.get(key) or "Unattributed", 0) + 1
    return out

# Measured, not derived: the rows a single record-group query returns from LAC's
# browse interface, which stops at 50 rows and whose sk parameter repeats the
# last page rather than offsetting. These are page caps, not totals, and they are
# here so the prose assertion in generate_pages.py has one place to read and the
# number can never be quietly treated as a count of the collection.
#
# They are NOT derived from scrape_lac_full.py's output even though that script
# makes the same single-query sweep, because that script is the narrow tool: it
# would write its ~207 rows over the real index if it ran unguarded, and it no
# longer does. scrape_lac_matrix.py is what produces the 1,510 rows published
# as lac.json; these four numbers describe the shape of LAC's interface, not
# anything that script counts.
SINGLE_GROUP_QUERY_CAPS = {"Department of National Defence": 51,
                           "Department of Transport": 54,
                           "National Research Council": 50,
                           "Royal Canadian Mounted Police": 51}

_titles = _tally([r for r in lac if r.get("doc_title")], "doc_title")
# The Shag Harbour paper trail. Matching on the place name alone catches four
# other Barrington rows -- one dated Nov. 1970 and three with no date -- so the
# set is pinned to the sighting date the cards on archive.html actually claim.
_shag = [r for r in lac if r.get("location") == "Barrington Passage, NS"
         and r.get("sighting_date") == "10/5/1967"]
stats = {
    "total": len(lac),
    "single_group_query_caps": SINGLE_GROUP_QUERY_CAPS,
    "by_group": _tally(lac, "record_group"),
    "by_route": _tally(lac, "via"),
    "with_doc_date": sum(1 for r in lac if not str(r.get("doc_date", "[")).startswith("[")),
    "with_location": sum(1 for r in lac if not str(r.get("location", "[")).startswith("[")),
    "with_sighting_date": sum(1 for r in lac if not str(r.get("sighting_date", "[")).startswith("[")),
    "distinct_titles": len(_titles),
    "titles": _titles,
    "shag_harbour_paper_trail": {
        "location": "Barrington Passage, NS",
        "sighting_date": "10/5/1967",
        "isn": "4733",
        "record_group": "National Research Council",
        "count": len(_shag),
        "via": "province + record group",
        # LAC writes dates M/D/YYYY, which does not sort as text: "12/5/1967"
        # sorts before "12/19/1967". Sort on the tuple so the range is real.
        "doc_dates": sorted({r["doc_date"] for r in _shag},
                            key=lambda d: tuple(int(x) for x in d.split("/"))),
        "note": ("None of these are reachable by the record-group query alone -- they only "
                 "surface once a province is added. The record-group route returns 49 NRC rows "
                 "with no location cited at all. A substring match on the place name returns 26 "
                 "rows; four of them are other Barrington reports, one dated Nov. 1970."),
    },
    "note": ("doc_title is a series title, not a description of the individual document: "
             "the 1,510 rows carry %d distinct values between them, because the holdings are "
             "scanned images catalogued at series level. Coverage is the union of 59 distinct "
             "queries against an interface that caps each one at 50 rows." % len(_titles)),
}
w(os.path.join(DATA, "lac_stats.json"), stats)

# ------------------------------------------------- declassified PDF volumes
docs = []
thumbs_src = os.path.join(ROOT, ".thumbs")

def thumb_for(pdf_path, ident):
    """First-page thumbnail for a document card.

    Prefers a cached render in .thumbs/, and falls back to asking macOS Quick Look
    (qlmanage) to rasterise page one, so the cards survive a clean checkout.
    """
    src = os.path.join(thumbs_src, os.path.basename(pdf_path) + ".png")
    dst = os.path.join(THUMBS, ident + ".png")
    if not os.path.exists(dst):
        if os.path.exists(src):
            shutil.copy(src, dst)
        elif os.path.exists(pdf_path):
            os.makedirs(thumbs_src, exist_ok=True)
            try:
                subprocess.run(["qlmanage", "-t", "-s", "420", "-o", thumbs_src, pdf_path],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
                if os.path.exists(src):
                    shutil.copy(src, dst)
            except (OSError, subprocess.SubprocessError):
                pass
    return "assets/thumbs/%s.png" % ident if os.path.exists(dst) else None

# Black Vault / ATIP Canada FOIA parts
#
# The parts table is embedded rather than globbed off the local PDFs. The PDFs
# are not committed -- publish.sh's whole point is that the archive's 1 GB of
# PDFs stays out of the repo -- so the glob silently produced a releases.json
# with none of the 29 parts on every machine but the one holding the archive,
# fresh checkouts included. The page ranges are the release's own: parts run
# 300 pages each except part 13 (3601-3901), part 14, which starts on the
# shared page 3901, and part 29, which ends at 8759, the end of the file.
# Local PDFs, when present, are still used -- for first-page thumbnails.
FOIA_PARTS = [
    (1, 1, 300), (2, 301, 600), (3, 601, 900), (4, 901, 1200),
    (5, 1201, 1500), (6, 1501, 1800), (7, 1801, 2100), (8, 2101, 2400),
    (9, 2401, 2700), (10, 2701, 3000), (11, 3001, 3300), (12, 3301, 3600),
    (13, 3601, 3901), (14, 3901, 4200), (15, 4201, 4500), (16, 4501, 4800),
    (17, 4801, 5100), (18, 5101, 5400), (19, 5401, 5700), (20, 5701, 6000),
    (21, 6001, 6300), (22, 6301, 6600), (23, 6601, 6900), (24, 6901, 7200),
    (25, 7201, 7500), (26, 7501, 7800), (27, 7801, 8100), (28, 8101, 8400),
    (29, 8401, 8759),
]
_local_foia = {}
for _pdf in glob.glob(os.path.join(ROOT, "03-declassified/canufodoc/*.pdf")):
    _m = re.search(r"CanUFODoc_(\d+)_pages_(\d+)-(\d+)\.pdf", os.path.basename(_pdf))
    if _m:
        _local_foia[int(_m.group(1))] = _pdf
for _idx, _p1, _p2 in FOIA_PARTS:
    if _idx in _local_foia:
        _lm = re.search(r"CanUFODoc_(\d+)_pages_(\d+)-(\d+)\.pdf",
                        os.path.basename(_local_foia[_idx]))
        if (int(_lm.group(2)), int(_lm.group(3))) != (_p1, _p2):
            print("build_site_data: WARNING local PDF for part %d spans %s-%s, "
                  "table says %d-%d; the table is what publishes"
                  % (_idx, _lm.group(2), _lm.group(3), _p1, _p2), file=sys.stderr)
for idx, p1, p2 in FOIA_PARTS:
    ident = "CAN-UAP-D%03d" % idx
    pdf = _local_foia.get(idx, os.path.join(
        ROOT, "03-declassified/canufodoc/CanUFODoc_%d_pages_%d-%d.pdf" % (idx, p1, p2)))
    docs.append({
        "id": ident,
        "title": "Canada FOIA Release, Part %02d" % idx,
        "subtitle": "Pages %s-%s of the Canadian federal UFO file release" % (f"{p1:,}", f"{p2:,}"),
        "source": "Department of National Defence / federal departments (ATIP-FOIA)",
        "pages": p2 - p1 + 1,
        "pageRange": [p1, p2],
        "date": "1947-1983",
        "location": "Canada",
        "type": "pdf",
        "release": "02",
        "file": "https://documents.theblackvault.com/documents/ufos/canada/" +
                urllib.parse.quote("Canada - FOIA Part %02d - Pages %d-%d.pdf" % (idx, p1, p2)),
        "thumb": thumb_for(pdf, ident),
    })

# CIRVIS compilation. A single fixed entry, like the official reports below:
# it used to be globbed off the local PDF, so it vanished from releases.json
# on every checkout without the archive -- the same failure as the FOIA parts.
_cirvis = sorted(glob.glob(os.path.join(ROOT, "03-declassified/cirvis/*.pdf")))
pdf = _cirvis[0] if _cirvis else os.path.join(
    ROOT, "03-declassified/cirvis/CIRVIS--Canada-2010-2019.pdf")
ident = "CAN-UAP-D101"
docs.append({
        "id": ident,
        "title": "CIRVIS Reports, Canada 2010-2019",
        "subtitle": "Vital-information sighting reports filed by Canadian pilots, mariners and the public",
        "source": "Transport Canada / DND / Canadian Coast Guard",
        "pages": None,
        "pageRange": [0, 0],
        "date": "2010-2019",
        "location": "Canada / Arctic / three oceans",
        "type": "pdf",
        "release": "03",
        "file": "https://documents2.theblackvault.com/documents/ufos/CIRVIS--Canada-2010-2019.pdf",
        "thumb": thumb_for(pdf, ident),
    })

# Official Government of Canada reports held locally or served centrally
official = [
    {
        "id": "CAN-UAP-D201",
        "title": "Report of the Sky Canada Project",
        "subtitle": "Management of Public Reporting of Unidentified Aerial Phenomena in Canada - 59 pages, 14 recommendations",
        "source": "Office of the Chief Science Advisor of Canada",
        "pages": 59, "pageRange": [1, 59],
        "date": "2025-06", "location": "Ottawa, ON", "type": "pdf", "release": "04",
        "file": "https://www.science.gc.ca/site/science/sites/default/files/documents/sky-canada-report.pdf",
        "thumb": thumb_for(os.path.join(ROOT, "02-official-open-data/ocsa-ufo-report.pdf"), "CAN-UAP-D201"),
    },
    {
        "id": "CAN-UAP-D202",
        "title": "Sky Canada Project - January 2025 Preview",
        "subtitle": "16-page preview of the forthcoming OCSA report on UAP reporting in Canada",
        "source": "Office of the Chief Science Advisor of Canada",
        "pages": 16, "pageRange": [1, 16],
        "date": "2025-01", "location": "Ottawa, ON", "type": "pdf", "release": "04",
        "external": "https://www.science.gc.ca/site/science/sites/default/files/documents/Sky-Canada-Preview-January-2025.pdf",
        "thumb": None,
    },
    {
        "id": "CAN-UAP-D203",
        "title": "Canada's UFOs: the search for the unknown",
        "subtitle": "Library and Archives Canada - approx. 9,500 digitized records from four federal departments, 1947-early 1980s",
        "source": "Library and Archives Canada",
        "pages": 9500, "pageRange": [0, 0],
        "date": "1947-1983", "location": "Canada", "type": "database", "release": "01",
        "external": "https://www.canada.ca/en/library-archives/collection/research-help/science-technology/ufos.html",
        "thumb": None,
    },
    {
        "id": "CAN-UAP-D204",
        "title": "CADORS - Civil Aviation Daily Occurrence Reporting System",
        "subtitle": "Transport Canada's daily aviation occurrence database; UAP sightings are filed here. Bulk CSV data available on the Open Government Portal.",
        "source": "Transport Canada",
        "pages": None, "pageRange": [0, 0],
        "date": "current", "location": "Canada", "type": "database", "release": "05",
        # The published link is the dataset's Open Government Portal page --
        # the same URL endpoints.json carries for the CADORS bulk data. The
        # older tc.canada.ca CADORS page 404s, and the wwwapps search
        # interface this pointed at before is not what the site publishes.
        "external": "https://open.canada.ca/data/en/dataset/a348c1d1-2392-4595-b5e2-c6a244a7e87f",
        "thumb": None,
    },
    {
        "id": "CAN-UAP-D205",
        "title": "Open Government Data Catalogue - UAP/UFO searches",
        "subtitle": "Live CKAN API queries for UFO, UAP and CADORS datasets on open.canada.ca",
        "source": "Government of Canada Open Data",
        "pages": None, "pageRange": [0, 0],
        "date": "current", "location": "Canada", "type": "api", "release": "05",
        # This was open.canada.ca/data/en/dataset?q=UFO, a 400. The portal's
        # human search page rejects deep links outright -- every query parameter
        # tried returns "Unknown search syntax" -- so it is not a usable URL to
        # publish. The CKAN API behind it takes q= and answers.
        "external": "https://open.canada.ca/data/api/3/action/package_search?q=UFO",
        "thumb": None,
    },
    {
        "id": "CAN-UAP-D206",
        "title": "NORAD downing of a high-altitude object, Yukon",
        "subtitle": "11 February 2023 - object downed over Yukon Territory; RCMP recovered debris from a lake shore",
        "source": "NORAD / RCMP (reported by OCSA)", "pages": None, "pageRange": [0, 0],
        "date": "2023-02-11", "location": "Yukon Territory", "type": "record", "release": "05",
        "external": "https://www.science.gc.ca/site/science/sites/default/files/documents/sky-canada-report.pdf",
        "thumb": None,
    },
]
docs.extend(official)

# Library and Archives Canada record-group cards (release 01)
counts = {}
for r in lac:
    counts[r["record_group"]] = counts.get(r["record_group"], 0) + 1
for gi, (grp, (isn, abbr)) in enumerate(FUND.items(), start=1):
    docs.append({
        "id": "CAN-UAP-A%02d" % gi,
        "title": grp,
        "subtitle": "%d digitized descriptions, %s fonds (ISN %s) - browse the live LAC database"
                    % (counts.get(grp, 0), abbr, isn),
        "source": "Library and Archives Canada",
        "pages": None, "pageRange": [0, 0],
        "date": "1947-1983", "location": "Canada", "type": "database",
        "release": "01",
        "external": LAC_BROWSE.format(grp=grp.replace(" ", "+")),
        "thumb": None,
    })


releases = [
    {"n": "01", "title": "The federal UFO file, indexed",
         "date": "Sept. 29, 2026",
         "blurb": "1,510 archival descriptions from the four federal bodies that kept Canada's UFO records - "
                  "National Defence, Transport, the National Research Council and the RCMP - indexed and linked "
                  "straight into Library and Archives Canada's live database. Assembled from 59 separate queries, "
                  "because the browse interface caps each one at fifty rows and its pagination repeats the same "
                  "final page."},
    {"n": "02", "title": "Canada FOIA release, parts 01-29",
         "date": "Sept. 29, 2026",
         "blurb": "8,759 pages of the Canadian federal UFO file, released under access-to-information and "
                  "mirrored as 29 searchable PDF volumes. Correspondence, sightings, memos and procedures, 1947-1983."},
    {"n": "03", "title": "CIRVIS reports, 2010-2019",
         "date": "Sept. 29, 2026",
         "blurb": "A decade of reports filed under Canada's mandatory vital-information sighting rules by "
                  "pilots, vessel crews and observers across Canadian airspace and waters."},
    {"n": "04", "title": "Sky Canada Project",
         "date": "Sept. 29, 2026",
         "blurb": "The Office of the Chief Science Advisor's June 2025 report on how Canada receives, handles "
                  "and publishes UAP reports - plus its January 2025 preview."},
    {"n": "05", "title": "Open data and live endpoints",
         "date": "Sept. 29, 2026",
         "blurb": "Working links into open.canada.ca, CADORS, Library and Archives Canada, science.gc.ca and "
                  "the other endpoints that return Canada's UAP record today."},
]

if not lac:
    raise SystemExit("build_site_data: the LAC index is empty (0 descriptions). "
                     "Refusing to publish an archive index with nothing in it.")
if not docs:
    raise SystemExit("build_site_data: no release documents were found. "
                     "Refusing to publish.")

w(os.path.join(DATA, "releases.json"), {"releases": releases, "documents": docs})

print("documents:", len(docs), "| lac records:", len(lac))
