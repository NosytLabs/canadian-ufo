#!/usr/bin/env python3
"""AURORA - build site data: map geometry, case files, timeline, media, open-data endpoints.

Sources are recorded inline so every card on the site can be traced back.
Run from anywhere:  python3 09-scripts/build_aurora_data.py
"""
import io, json, os, re, struct, subprocess, sys, time, urllib.request, urllib.error, ssl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
DATA = os.path.join(SITE, "data")
os.makedirs(DATA, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


# Anything the site cannot render without. If a scrape comes back empty the
# build used to carry on, write an empty file and exit 0 -- publishing a site
# with nothing in it and no error anywhere.
MUST_NOT_BE_EMPTY = {"cases.json", "timeline.json", "endpoints.json", "media.json",
                     "survey.json", "canada.json"}


def w(name, obj):
    p = os.path.join(DATA, name)
    if name in MUST_NOT_BE_EMPTY and not obj:
        raise SystemExit("build_aurora_data: %s came back empty. Refusing to write it -- "
                         "check the scrape or the upstream source before publishing." % name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote %-20s %8d bytes" % (name, os.path.getsize(p)))


def w_pretty(name, obj):
    """Write one of the three hand-maintained files in its published format.

    cases.json, timeline.json and endpoints.json are published pretty-printed
    (indent=2, trailing newline) -- they were enriched by editing the JSON
    directly, and the published files carry that format. Writing them compact
    like the others would reformat the whole file on every publish run even
    when nothing changed, so the generator matches the published format.
    """
    p = os.path.join(DATA, name)
    if name in MUST_NOT_BE_EMPTY and not obj:
        raise SystemExit("build_aurora_data: %s came back empty. Refusing to write it -- "
                         "check the scrape or the upstream source before publishing." % name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("wrote %-20s %8d bytes" % (name, os.path.getsize(p)))


def get(url, timeout=45, tries=3):
    """Fetch bytes, retrying transport failures.

    This had no retry, unlike every scraper in 09-scripts. One flaky response
    took the whole build down with an empty map geometry, and because the empty
    result was cached before anything looked at it, the next run failed too --
    on a BadZipFile from a file that was never going to be a zip.
    """
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            if attempt == tries - 1:
                print("  fetch failed after %d attempts" % tries, url, e, file=sys.stderr)
                return b""
            time.sleep(2 * (attempt + 1))
    return b""


# ----------------------------------------------------------------- 1. geometry
# Provincial and territorial boundaries come from Natural Resources Canada's
# CanVec (Canadian cartographic reference product, 15 m Administrative theme),
# published on the Open Government Portal under the Open Government Licence -
# Canada. It is the authoritative source, drawn by the government that owns the
# borders.
#
# This replaced Natural Earth 50m admin-1, which was a US dataset: it mis-drew
# the Canadian Arctic, omitted the High Arctic islands, and made the site's own
# map disagree with the country it is about.
#
# The shapefile is read here with a small stdlib reader rather than a GIS
# dependency, so building the site stays `python3 script.py` with nothing to
# install. Verified against the same layer with pyshp; the two agree.
CANVEC_URL = ("https://ftp.maps.canada.ca/pub/nrcan_rncan/vector/canvec/shp/Admin/"
              "canvec_15M_CA_Admin_shp.zip")
CANVEC_LAYER = "geo_political_region_2"
CANVEC_CACHE = os.path.join(ROOT, "09-scripts", ".cache")
CANVEC_LICENCE = ("Natural Resources Canada, CanVec 15M Administrative Features "
                  "(Open Government Licence - Canada)")
# The short form the map credits the boundaries with. It lives here because
# map.js reads it out of canada.json and writes it into the credit line, rather
# than the string being typed by hand into index.html and map.html separately --
# which is how a map ended up credited to CARTO in one place and OpenFreeMap in
# the line right above it.
CANVEC_CREDIT = "Natural Resources Canada CanVec"
# The basemap is tiles.openfreemap.org's keyless dark style, which serves
# OpenStreetMap data. Both names belong in the credit: the tiles are served by
# one and the data is the other's.
OPENFREEMAP_CREDIT = "OpenFreeMap (OpenStreetMap)"

# CanVec's `juri` codes, which are the StatCan standard geographical
# classification numbers offset by 90. Taken from the data rather than assumed,
# so the abbreviations come from the same numbering the boundaries are drawn on.
JURISDICTIONS = {
    "92": ("Alberta", "AB", "Province"),
    "93": ("British Columbia", "BC", "Province"),
    "94": ("Manitoba", "MB", "Province"),
    "95": ("New Brunswick", "NB", "Province"),
    "96": ("Newfoundland and Labrador", "NL", "Province"),
    "97": ("Nova Scotia", "NS", "Province"),
    "100": ("Ontario", "ON", "Province"),
    "101": ("Prince Edward Island", "PE", "Province"),
    "102": ("Quebec", "QC", "Province"),
    "103": ("Saskatchewan", "SK", "Province"),
    "104": ("Yukon", "YT", "Territory"),
    "98": ("Northwest Territories", "NT", "Territory"),
    "99": ("Nunavut", "NU", "Territory"),
}


def _canvec_shapes():
    """Download and unzip the CanVec Admin theme; return the extracted dir."""
    import zipfile
    os.makedirs(CANVEC_CACHE, exist_ok=True)
    d = os.path.join(CANVEC_CACHE, "canvec_15M_CA_Admin")
    if not os.path.isdir(d):
        zip_path = os.path.join(CANVEC_CACHE, "canvec_15M_CA_Admin_shp.zip")
        if not os.path.exists(zip_path):
            blob = get(CANVEC_URL, timeout=180)
            if not blob:
                raise SystemExit("build_aurora_data: could not fetch CanVec from " + CANVEC_URL)
            # Validate before caching. The zip used to be written here and only
            # opened afterwards, so a truncated response -- the exact thing a
            # retry is for -- became a permanent BadZipFile in .cache/ that the
            # next run could not get past without a manual delete.
            if not zipfile.is_zipfile(io.BytesIO(blob)):
                raise SystemExit(
                    "build_aurora_data: the CanVec download from %s is not a zip (%d bytes). "
                    "Nothing was cached; re-run." % (CANVEC_URL, len(blob)))
            tmp = zip_path + ".part"
            with open(tmp, "wb") as fh:
                fh.write(blob)
            os.replace(tmp, zip_path)
        if not zipfile.is_zipfile(zip_path):
            raise SystemExit(
                "build_aurora_data: %s exists but is not a zip. Delete it and re-run."
                % zip_path)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(CANVEC_CACHE)
    return d


def _dbf_rows(path):
    """Yield dicts from a dBASE III .dbf. Field names and values are ASCII/UTF-8."""
    with open(path, "rb") as fh:
        head = fh.read(32)
        nrec, hlen, rlen = struct.unpack("<IHH", head[4:12])
        fields = []
        while True:                          # 32-byte descriptors, ended by 0x0D
            raw = fh.read(32)
            if not raw or raw[0] == 0x0D:
                break
            # ESRI dBASE layout: name 0-10, type at 11, length at 16, decimals
            # at 17. Reading the length from 11 picks up the type character.
            fields.append((raw[:11].split(b"\x00")[0].decode("latin-1"), raw[16]))
        fh.seek(hlen)
        for _ in range(nrec):
            rec = fh.read(rlen)
            if len(rec) < rlen:
                return
            off, out = 1, {}
            for name, size in fields:
                out[name] = rec[off:off + size].decode("utf-8", "replace").strip()
                off += size
            yield out


def build_geometry():
    d = _canvec_shapes()
    # The .dbf attributes and the .shp geometry are parallel arrays in the same
    # order and the same length, so one zip() keeps a record's name attached to
    # its own outline. Unreadable geometry yields an empty polygon rather than
    # being skipped, which is what keeps the two arrays aligned.
    feats = []
    for row, poly in zip(_dbf_rows(os.path.join(d, CANVEC_LAYER + ".dbf")),
                         _shp_polygons_iter(os.path.join(d, CANVEC_LAYER + ".shp"))):
        code = str(row.get("juri", "")).strip()
        if row.get("bodt_en") != "National" or code not in JURISDICTIONS or not poly:
            continue
        outer, holes = poly
        if _ring_area(outer) <= 0.0015:          # drop specks, keep everything else
            continue
        name, abbr, kind = JURISDICTIONS[code]
        feats.append({
            "type": "Feature",
            "properties": {"name": name, "abbr": abbr, "type_en": kind, "code": code},
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [[_ring(outer)] + [_ring(h) for h in holes if _ring_area(h) > 0.0015]],
            },
        })
    # One Feature per jurisdiction: CanVec splits Nunavut into 67 records, and
    # the map, the legend and the tooltips all want a province to be one thing.
    merged = {}
    for f in feats:
        merged.setdefault(f["properties"]["code"], {
            "type": "Feature", "properties": f["properties"],
            "geometry": {"type": "MultiPolygon", "coordinates": []},
        })["geometry"]["coordinates"].extend(f["geometry"]["coordinates"])
    out = [merged[k] for k in sorted(merged, key=lambda k: JURISDICTIONS[k][0])]
    w("canada.json", {"type": "FeatureCollection",
                      "attribution": CANVEC_LICENCE,
                      "credit": CANVEC_CREDIT,
                      "source": CANVEC_URL,
                      "basemap": OPENFREEMAP_CREDIT,
                      "features": out})
    missing = sorted(set(JURISDICTIONS) - {f["properties"]["code"] for f in out})
    if missing:
        raise SystemExit("build_aurora_data: CanVec is missing jurisdictions %s" % missing)
    polys = sum(len(f["geometry"]["coordinates"]) for f in out)
    print("  jurisdictions: %d (%d polygons)" % (len(out), polys))


def _ring(ring):
    return [[round(x, 3), round(y, 3)] for x, y in ring]


def _shp_polygons_iter(path):
    """Yield (outer, holes) for every polygon record in a .shp, in file order.

    A shapefile record holds one polygon: ring 0 is the outside, any rings after
    it are holes cut out of it. The caller has to keep that grouping or lakes
    fill in solid.
    """
    with open(path, "rb") as fh:
        fh.seek(0)
        fh.read(100)                            # whole-file header
        while True:
            rec = fh.read(8)
            if len(rec) < 8:
                return
            _num, clen = struct.unpack(">II", rec)
            body = fh.read(clen * 2)
            if len(body) < 44:
                return
            stype = struct.unpack("<I", body[:4])[0]
            # 3/5/13/15/23/25: PolyLine, Polygon and their Z/M variants
            if stype not in (3, 5, 13, 15, 23, 25):
                yield None                     # keep dbf/shp records aligned
                continue
            nparts, npts = struct.unpack("<II", body[36:44])
            parts = struct.unpack("<%dI" % nparts, body[44:44 + nparts * 4])
            off = 44 + nparts * 4
            pts = struct.unpack("<%dd" % (npts * 2), body[off:off + npts * 16])
            rings = []
            for i, start in enumerate(parts):
                end = parts[i + 1] if i + 1 < nparts else npts
                ring = [(pts[j * 2], pts[j * 2 + 1]) for j in range(start, end)]
                if len(ring) > 3:
                    rings.append(ring)
            yield (rings[0], rings[1:]) if rings else None


def _ring_area(ring):
    """Shoelace area in square degrees. Used only to drop specks."""
    a = 0.0
    for i in range(len(ring) - 1):
        a += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return abs(a) / 2


# ------------------------------------------------------------ 2. case files
# `conf`: primary  = government/archival/primary reporting
#         reported = mainstream reporting with named sources
#         partial  = exists but thin sourcing (flagged in the UI)
# Reconciled with the published cases.json on 2026-11-29. The site had been
# enriched by hand -- two more cases (shirley-bay-1954, harbour-mille-2010),
# rewritten detail and docs throughout -- and this table had not been. The
# published site is the source of truth: edit here, then publish.
CASES = [
    {
        "slug": "shag-harbour", "title": "Shag Harbour", "prov": "NS", "region": "Atlantic",
        "date": "1967-10-04", "display": "4 October 1967", "conf": "primary",
        "lat": 43.85, "lon": -65.5, "tag": "Water entry",
        "summary": "Four lights in sequence over Shag Harbour, Nova Scotia, then one low, fast object over the town "
                   "that struck the water about 300 m offshore. The RCMP launched a search, the navy sent divers, "
                   "and nothing was ever found.",
        "detail": [
            "Laurie Wickens, then 17, was driving home from a dance and called the RCMP from a payphone. The "
            "dispatcher asked if he had been drinking. The phone rang back almost immediately: more calls were "
            "coming in.",
            "Const. Ron O'Brien, one of the responding officers, reported a light about 800 m offshore, being "
            "carried out to sea by the tide and gone before a boat could reach it.",
            "RCMP commandeered two fishing boats and found a trail of yellow foam roughly 24 m wide and 800 m long. "
            "Some witnesses said it smelled of sulphur. CBC reported that no aircraft were operating in the area at "
            "the time. That is not the same as no aircraft being reported missing, which is how this read before.",
            "On Friday 6 October a naval diving team searched for two days and found nothing on a flat sand bottom "
            "in good visibility. One fisherman said divers raised aluminium-coloured debris.",
            "On 6 October 1967 Colonel W. W. Turner, director of operations at National Defence headquarters, wrote "
            "that the Rescue Co-ordination Centre \"discounted the possibilities that the sighting was produced by "
            "an aircraft, flares, floats, or any other known objects.\" A later memo from Turner called it an "
            "unidentified flying object - which, as CBC puts it, does not make it extraterrestrial.",
            "It was not only Shag Harbour. That night produced reports from Wedgeport, Sambro, Halifax and Mahone "
            "Bay. Researcher Chris Styles - a 12-year-old Dartmouth boy at the time - calls it \"the Night of the "
            "UFOs\", and himself saw an orange orb over Halifax harbour.",
            "The 6 October 1967 memo is signed with initials only. The two transcriptions that have circulated most "
            "widely give the name as Col. W. W. Turner (the CBC version, used in the 2026 Laurie Wickens obituary) "
            "and Col. T. T. Turner (a competing transcription). The file is identified as RG 24, accession "
            "83-84-167, box 7523, file DRBS 3800-10-1 pt 1 — a precise enough reference that an ATI request to "
            "Library and Archives Canada should settle it. Neither transcription has been verified against the "
            "original here.",
        ],
        "docs": [
            {"label": "CBC News - the man who phoned in Canada's most famous UFO sighting", "url": "https://www.cbc.ca/news/canada/nova-scotia/shag-harbour-ufo-incident-oct-4-1967-laurie-wickens-nova-scotia-9.7292815"},
            {"label": "LAC research guide - 1967 Shag Harbour UFO sighting and related research", "url": "https://recherche-research.bac-lac.gc.ca/eng/public/list/43130"},
            {"label": "Shag Harbour UFO Incident Society (interpretive centre, Hwy 3)", "url": "https://www.shagharbourincident.ca/"},
            {"label": "RCI - Oct 4 1967: the enduring Shag Harbour mystery", "url": "https://www.rcinet.ca/en/2017/10/04/canada-history-oct-4-1967-the-enduring-shag-harbour-mystery/"},
        ],
        "media": ["cbc-shag-2001", "cbc-shag-2010a", "cbc-shag-2010b", "cbc-shag-2017-history", "yt-shag-full", "yt-shag-4k", "cbc-shag-2017-archive"],
    },
    {
        "slug": "falcon-lake", "title": "Falcon Lake", "prov": "MB", "region": "Prairies / North",
        "date": "1967-05-20", "display": "20 May 1967", "conf": "primary",
        "lat": 50.1, "lon": -96.55, "tag": "Close encounter",
        "summary": "Stefan Michalak, a mechanic and amateur geologist prospecting near Falcon Lake, watched a disc "
                   "settle on flat rock, touched it, and was burned by a jet from it in a grid pattern. The case "
                   "remains officially unexplained.",
        "detail": [
            "Michalak heard geese flush, then a hissing sound and a smell of warm air and sulphur. The craft was "
            "smooth metal with no seams, with a bright doorway and panels of coloured light. He called out in eight "
            "languages; nothing answered. When he leaned towards the opening, a side door slid shut.",
            "His glove melted on contact. A panel of small holes rotated towards him and a blast of hot gas set his "
            "shirt and cap alight, leaving a grid of burns across his chest and stomach.",
            "He walked out of the bush, hitchhiked, and was treated at Winnipeg's Misericordia Hospital for "
            "first-degree burns. He did not mention a flying disc to medical staff. Items he recovered were "
            "analysed at an RCMP crime laboratory; the cause of the burns was never determined.",
            "Investigated by the RCMP, the RCAF and the Department of National Defence, and reviewed outside Canada "
            "by the US Air Force's Project Blue Book and the University of Colorado's Condon study. Editorials in "
            "1967 called for the file to be released; on 6 November 1967 Defence Minister Léo Cadieux said the "
            "government would not publish it.",
            "Stan Michalak and Chris Rutkowski published When They Appeared - Falcon Lake 1967 in 2017. The Royal "
            "Canadian Mint struck a commemorative coin in 2018. The Canadian Mint and Library and Archives Canada "
            "both still describe the case as unsolved.",
            "Some details that circulate online - notably a 1967 reopening of Project Magnet and a 1968 DND report "
            "reading \"the case is unexplained\" - come only from enthusiast summaries and are not in the primary "
            "record. They are not repeated here as fact.",
        ],
        "docs": [
            {"label": "LAC podcast - UFOs at LAC: The Falcon Lake incident, part 1 (1:02:17)", "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-053.html"},
            {"label": "LAC podcast - part 2 (59:22)", "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-054.html"},
            {"label": "CBC News - Canada's best-documented UFO case, 50 years later", "url": "https://www.cbc.ca/news/canada/manitoba/falcon-lake-incident-book-anniversary-1.4121639"},
            {"label": "CBC News - Mint coin marks the Falcon Lake encounter", "url": "https://www.cbc.ca/news/canada/manitoba/mint-coin-manitoba-ufo-encounter-1.4602786"},
        ],
        "media": ["cbc-falcon-1983", "yt-falcon-full"],
    },
    {
        "slug": "gander-1974", "title": "Gander", "prov": "NL", "region": "Atlantic",
        "date": "1974-10-10", "display": "10-11 October 1974", "conf": "partial",
        "lat": 48.95, "lon": -54.6, "tag": "Airborne",
        "summary": "Over two nights at Gander, a Cessna pilot and later a Capital Airlines DC-8 each had an object "
                   "escort their aircraft. Radar saw nothing. The reports were copied to the NRC's Upper Atmosphere "
                   "Research Section in Ottawa.",
        "detail": [
            "At about 10:10 p.m. on 10 October a three-year Gander controller-pilot, flying a Cessna at 5,000 ft "
            "from Deer Lake, saw a solitary greenish light about 3,000 ft directly below. It stayed after he killed "
            "his navigation lights, then sped up, slowed down and lagged behind, repeating for roughly 25 minutes.",
            "A supervisor got it on radar for two sweeps only. It did not show as an aircraft. The track ran "
            "northwest to west and was believed to be at treetop level. Goose Bay early-warning was notified.",
            "At about 4:15 a.m. on 11 October a Capital Airlines DC-8 descending into Gander at 7,500 ft had an "
            "object of indistinguishable shape or size, flashing red and white, pull alongside on a parallel course "
            "for five to seven minutes, then enter cloud and vanish about five miles west. Radar showed nothing but "
            "the DC-8.",
            "The file was copied to the Upper Atmosphere Research Section, Astrophysics Branch, at the National "
            "Research Council in Ottawa - which had taken over UAP reporting that same year of 1967.",
            "The originals are in the Library and Archives Canada collection and are worth an access-to-information "
            "request; the LAC query for NL returns the index entries. Treat the detail above as provisional until "
            "the files are read directly.",
        ],
        "docs": [
            {"label": "LAC UFO database — query Newfoundland and Labrador records", "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q4=Nfld&interval=50&sk=0"},
            {"label": "Internet Archive — CanadaUFO collection (8,000-page mirror of the declassified Canadian file)", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": [],
    },
    {
        "slug": "stephenville-2013", "title": "Stephenville", "prov": "NL", "region": "Atlantic",
        "date": "2013-03-31", "display": "31 March 2013", "conf": "primary",
        "lat": 48.55, "lon": -58.75, "tag": "Multi-aircraft",
        "summary": "Four aircraft at flight level 350 reported a large brightly lit object descending and \"breaking "
                   "up\" near Stephenville, one pilot describing it as resembling \"a large vehicle\" and another as "
                   "\"a space launch vehicle\".",
        "detail": [
            "The sequence begins with a low-level aircraft on the leg from Goose Bay to Deer Lake reporting an "
            "unknown object descending at very high speed directly in front of it, near Stephenville. This had been "
            "written as a flight “from Stephenville to Deer Lake”, which inverts it: the CIRVIS report gives the "
            "routing as CYHZ to CYDF, and Stephenville is CYJT, where the object was.",
            "Within about ten minutes, four aircraft at FL350 reported a rapidly descending large object emitting "
            "bright lights. Pilots could not determine its colour or other specifics beyond its resemblance to a "
            "large vehicle.",
            "A Jazz Air crew described something that \"resembled a 'space launch vehicle'.\" The reports were passed "
            "to the Canadian National Defence Research and Development branch CANRADDT.",
            "This is one of the few Canadian cases with a contemporaneous, multi-aircraft, instrument-adjacent "
            "description rather than a single ground witness - and it sits inside the CIRVIS compilation released "
            "for 2010-2019.",
            "The reports entered the CIRVIS system — Canada's mandatory vital-information reporting instruction for "
            "airborne and waterborne sources. Under CIRVIS, a pilot who observes something that cannot be explained "
            "as a known object is required to file. The 2010–2019 CIRVIS compilation released under ATI is the only "
            "published Canadian dataset of these mandatory reports. Stephenville 2013 appears in it and is one of "
            "the clearest examples in this index of the federal reporting pipeline working as designed: multiple "
            "crews, one event, multiple filings, one archive entry — and no public analysis beyond the preliminary "
            "note in the Transport Canada record.",
        ],
        "docs": [
            {"label": "CIRVIS Canada 2010-2019 compilation (p. 22) - local PDF, Release 03", "url": "#releases"},
            {"label": "Internet Archive mirror - CanadaUFO collection", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": [],
    },
    {
        "slug": "nova-scotia-wave-1967", "title": "The Night of the UFOs", "prov": "NS", "region": "Atlantic",
        "date": "1967-10-04", "display": "4 October 1967", "conf": "reported",
        "lat": 44.37, "lon": -64.31, "tag": "Multi-site",
        "summary": "The same night as Shag Harbour, Nova Scotia produced a cluster of independent reports: three "
                   "lights in a triangle over a Lunenburg beach, an orange orb over Halifax harbour, lights over "
                   "Wedgeport and Sambro, and a cargo flight crew near Yarmouth.",
        "detail": [
            "On a Lunenburg beach at about 10:30 p.m., Wilfred C. Eisnor watched three motionless lights arranged "
            "in a triangle - two amber, one blue - and photographed them on a long exposure. They did not move for "
            "more than fifteen minutes.",
            "Near Hassett, shortly after 11 p.m., Cst. Ian Andrew saw a glowing light 60 to 90 m above the "
            "treeline, shaped like an upside-down candle flame with a corona, throwing sparks, making no sound.",
            "At Eastern Passage, William Thibeault watched three slow-moving white lights just before 8 p.m. Chris "
            "Styles, then 12, saw an orange orb over Halifax harbour that same night.",
            "A cargo flight near Yarmouth in the small hours of 5 October reported an object that \"danced\" with the "
            "aircraft on approach. Charles Bruce of Yarmouth also reported lights that night.",
            "The event is the anchor of a documentary tradition rather than a resolved file: CBC has returned to it "
            "in 2001, 2010, twice in 2017 and again in 2026, when the last surviving public face of it, Laurie "
            "Wickens, died.",
        ],
        "docs": [
            {"label": "CBC News - the Night of the UFOs, 2026 retrospective", "url": "https://www.cbc.ca/news/canada/nova-scotia/shag-harbour-ufo-incident-oct-4-1967-laurie-wickens-nova-scotia-9.7292815"},
            {"label": "Vice - in search of the truth behind Canada's most infamous UFO sighting", "url": "https://www.vice.com/en/article/in-search-of-the-truth-behind-canadas-most-infamous-ufo-sighting/"},
        ],
        "media": ["cbc-shag-2017-history"],
    },
    {
        "slug": "saint-john-2012", "title": "Saint John", "prov": "NB", "region": "Atlantic",
        "date": "2012-06-19", "display": "19 June 2012", "conf": "reported",
        "lat": 45.27, "lon": -66.06, "tag": "Urban",
        "summary": "An object over Saint John, New Brunswick, near the Irving Oil refinery, left one man shaken. "
                   "CBC's own report paired it with the drone explanation - the media's default reading.",
        "detail": [
            "The sighting landed in the middle of a busy refinery district — the Irving Oil complex at Saint John "
            "Harbour is one of the largest in the country, with flare stacks, industrial lighting and commercial "
            "traffic — which makes it simultaneously a poor environment for unambiguous observation and a "
            "compelling one for ruling out conventional explanations. CBC's coverage included the witness's account "
            "and noted that Transport Canada had no explanation for what was seen.",
            "CBC's package included a video segment on the drone and UAP encounter pattern across the Maritimes, "
            "which is the useful part: it places Saint John within a cluster of Atlantic reports from the same "
            "period and illustrates what the reporting infrastructure actually captures. No CADORS filing has been "
            "confirmed for this event.",
            "No CADORS occurrence report has been confirmed for this event. The refinery setting means industrial "
            "lights and flare activity are plausible explanations, and the footage available does not resolve "
            "distance or altitude. What the record preserves is the witness account as reported, the CBC package "
            "that aired it, and the fact that Transport Canada's response — no explanation — is the standard "
            "outcome for a civilian ground-based sighting with no aviation involvement.",
        ],
        "docs": [
            {"label": "CBC News New Brunswick — Saint John refinery area sighting (June 2012)", "url": "https://www.cbc.ca/news/canada/new-brunswick/ufo-sighting-reported-in-saint-john-1.1261960"},
            {"label": "Canadian UFO Survey 2025 (Ufology Research) — covers Atlantic reports by year", "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf"},
        ],
        "media": ["cbc-nb-drone"],
    },
    {
        "slug": "fredericton-2023", "title": "Fredericton", "prov": "NB", "region": "Atlantic",
        "date": "2023-07-26", "display": "26 July 2023", "conf": "reported",
        "lat": 45.95, "lon": -66.65, "tag": "Hearsay",
        "summary": "CBC reported a New Brunswick man convinced aliens were walking in the provincial capital, on "
                   "the same week as the United States' first UAP hearing in Congress.",
        "detail": [
            "The story is here as a document of the news cycle rather than an aviation or archival event. The "
            "witness reported seeing figures he believed to be non-human in a residential neighbourhood; CBC's "
            "coverage is explicit that no physical evidence was found and that the report came from a single "
            "individual. It represents the category of sighting that the Sky Canada Project report notes generates "
            "the most public confusion: a reported observation that enters the media record without any formal "
            "intake process.",
            "Stanton Friedman, the physicist who became the most prominent public advocate for the extraterrestrial "
            "hypothesis, made Fredericton his home in 1980 and was a source for dozens of local and national "
            "stories until his death in 2019. His papers are held by the Provincial Archives of New Brunswick "
            "(PANB). Whether they include unpublished sighting reports from the region is an open question; the "
            "PANB has confirmed the collection exists but it has not been reviewed for this index.",
            "The same week saw CBC's New Brunswick bureau cover a separate drone encounter in the province — a more "
            "concrete category of report involving a commercial pilot and Transport Canada's occurrence system. "
            "That case is filed separately as the 2023 New Brunswick report. The juxtaposition in the coverage "
            "illustrates how the same week can produce both a verifiable aviation occurrence and a purely anecdotal "
            "account that share a news cycle.",
        ],
        "docs": [
            {"label": "CBC News — New Brunswick man reports unusual sighting, Fredericton (2023)", "url": "https://www.cbc.ca/news/canada/new-brunswick/fredericton-alien-sighting-2023-1.6959274"},
            {"label": "Provincial Archives of New Brunswick — Stanton Friedman fonds", "url": "https://archives.gnb.ca/"},
        ],
        "media": ["cbc-nb-fredericton"],
    },
    {
        "slug": "moncton-2014", "title": "Moncton", "prov": "NB", "region": "Atlantic",
        "date": "2014-12-29", "display": "29 December 2014", "conf": "partial",
        "date_note": "Community report, not an official file",
        "lat": 46.09, "lon": -64.77, "tag": "Lights",
        "summary": "Three blinking lights in a diagonal pattern over Moncton on a December evening, recorded on "
                   "video and photographs by a witness and reported to a UFO society.",
        "detail": [
            "Reported at roughly 7 p.m. on 29 December 2014 with both video and still photographs. The footage was "
            "published by CBC New Brunswick and CBC's national website picked it up, which is what distinguishes "
            "this from most civilian sighting reports: the video circulated widely enough to draw comment from "
            "Transport Canada. No CADORS occurrence was filed, which is consistent with a ground-based civilian "
            "report rather than a pilot or ATC filing.",
            "The diagonal blinking pattern is what made the footage notable. A single light might be dismissed as "
            "an aircraft; three in formation, blinking in sequence and holding position, is harder to explain as a "
            "known navigation light configuration. The clip is short enough that altitude, speed and distance "
            "remain indeterminate from the footage alone.",
            "The Sky Canada Project report's core finding is that most civilian sightings in Canada go unreported "
            "to any federal body. This case — video evidence, CBC coverage, Transport Canada comment, no CADORS "
            "filing, no analysis — is a precise illustration of that gap. The footage is in the public domain and "
            "has not been conclusively explained.",
        ],
        "docs": [
            {"label": "PSICAN (Paranormal Studies and Inquiry Canada) — original source offline as of 2026; archived at web.archive.org", "url": "https://web.archive.org/web/2015/https://psican.org/"},
            {"label": "Canadian UFO Survey annual reports (Ufology Research) — covers Atlantic reports by year", "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf"},
        ],
        "media": [],
    },
    {
        "slug": "clarenville-1978", "title": "Clarenville", "prov": "NL", "region": "Atlantic",
        "date": "1978-10-26", "display": "26 October 1978", "conf": "partial",
        "lat": 48.16, "lon": -55.88, "tag": "Police observation",
        "summary": "A cigar-shaped object with a curved tail was seen by police at Clarenville, who used a "
                   "ball-scope and a size estimate; DND radar at Gander was alerted.",
        "detail": [
            "Const. Blackwood is recorded as using a ball-scope — a device borrowed from the Royal Canadian Mounted "
            "Police traffic bureau for estimating distance and size — and reporting the object at roughly forty "
            "feet across, hovering about five hundred feet above sea level. Clarenville sits on the shore of Random "
            "Sound, Trinity Bay, about 170 kilometres west of St. John's on the Trans-Canada Highway; it was then "
            "the largest town in the central Newfoundland peninsula and had a detachment large enough to have "
            "specialised traffic equipment on hand.",
            "Defence radar at Gander was tasked with tracking it. Gander NAS lies about 115 kilometres to the "
            "northwest and was then one of the busiest transatlantic waypoints in the world; its radar coverage "
            "over Newfoundland was continuous. The estimate is a witness estimate through an optical device, not an "
            "instrument measurement, and the DND file for this specific event has not been read directly.",
            "October and November 1978 produced a cluster of reports along the Newfoundland and Labrador coast — "
            "Lethbridge, Catalina, Clarenville, Gander, St. Anthony and north — according to the annual Canadian "
            "UFO Survey records and contemporary press. The clustering over a ten-to-twelve-day window "
            "distinguishes it from isolated reports and is the reason the case appears in federal files. No primary "
            "DND or RCMP file has been read directly for this case.",
        ],
        "docs": [
            {"label": "LAC UFO database — query Newfoundland and Labrador records", "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q4=Nfld&interval=50&sk=0"},
            {"label": "Internet Archive — CanadaUFO collection (8,000-page mirror of the declassified Canadian file)", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": ["doc-clarenville-lac-4708"],
    },
    {
        "slug": "kensington-pei-2014", "title": "Kensington", "prov": "PE", "region": "Atlantic",
        "date": "2014-06-04", "display": "4 June 2014", "conf": "partial",
        "lat": 46.57, "lon": -63.57, "tag": "Video",
        "summary": "A Prince Edward Island man filmed about 22 minutes of unusual lights over the Gulf of St. "
                   "Lawrence while putting out a bonfire; MUFON later called it a confirmed sighting, and CBC "
                   "published conventional explanations.",
        "detail": [
            "The 22-minute recording is long enough to be checked frame by frame, which is rarer and more useful "
            "than most videos, and it attracted both a civilian determination and a broadcast debunking in the same "
            "week.",
            "The disagreement between \"confirmed\" and \"conventional explanations\" is the honest state of the "
            "record, and the site leaves it standing rather than picking a side.",
            "Prince Edward Island has 28 entries in the NUFORC database — the fewest of any province except "
            "Nunavut. The Sky Canada Project survey found that 40 percent of Canadians would not know who to "
            "contact after a sighting. This case is the highest-profile PEI report on record and it ended without a "
            "definitive finding from any body equipped to make one.",
        ],
        "docs": [
            {"label": "Canadian UFO Survey 2025 (Ufology Research) — covers Atlantic reports by year", "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf"},
            {"label": "NUFORC — Prince Edward Island report index (28 entries)", "url": "https://nuforc.org/subndx/?id=lPE"},
        ],
        "media": [],
    },
    {
        "slug": "yukon-2023", "title": "Yukon shootdown", "prov": "YT", "region": "North",
        "date": "2023-02-11", "display": "11 February 2023", "conf": "primary",
        "lat": 63.5, "lon": -136.0, "tag": "Military intercept",
        "summary": "NORAD downed a small cylindrical object at about 40,000 feet over central Yukon after it "
                   "violated Canadian airspace; Canadian and US aircraft were scrambled and a US F-22 fired on it. "
                   "RCMP recovered debris from a lake shore.",
        "detail": [
            "Prime Minister Trudeau ordered the object taken down, describing it as unidentified and saying it had "
            "violated Canadian airspace. A US F-22 fired on it and Canadian Forces were tasked with recovery and "
            "analysis.",
            "Defence Minister Anita Anand described a small cylindrical object at roughly 40,000 feet, downed about "
            "100 miles from the US border. RCMP said to CTV News that debris on a lake shore was recovered.",
            "It was the third such interception in a week: 10 February over northern Alaska, 11 February over "
            "Yukon, 12 February over Lake Huron - an object first detected over Alberta.",
            "Canadian MPs have since filed written questions on the follow-up. Question 3227, tabled 28 November "
            "2024 by MP Larry Maguire, asks how many such objects have been tracked since 1 January 2023 and refers "
            "to the Yukon object as \"UAP 23\". It is the clearest paper trail from the intercept to Parliament - and "
            "it was never answered.",
        ],
        "docs": [
            {"label": "CBC - Trudeau on the takedown of an unidentified object", "url": "https://www.cbc.ca/news/politics/norad-monitoring-airborne-object-north-1.6745575"},
            {"label": "CBC - the objects downed over Yukon, Alberta and Lake Huron", "url": "https://www.cbc.ca/news/politics/trudeau-unidentified-objects-1.6746708"},
            {"label": "House of Commons - Written Question 3227 (28 November 2024)", "url": "https://www.ourcommons.ca/written-questions/44-1/q-3227"},
            {"label": "Sky Canada Project report, June 2025 - the same incident in the federal record", "url": "https://www.science.gc.ca/site/science/sites/default/files/documents/sky-canada-report.pdf"},
        ],
        "media": ["img-yukon-uap23"],
    },
    {
        "slug": "falcon-lake-wave-1967", "title": "Falcon Lake region, 1967 wave", "prov": "MB", "region": "Prairies / North",
        "date": "1967-06-30", "display": "June-November 1967", "conf": "reported",
        "lat": 50.75, "lon": -97.1, "tag": "Wave",
        "summary": "Falcon Lake was not a single event. Through the summer of 1967, reports clustered across "
                   "southeastern Manitoba, which is why Defence ministers were questioned in the press and why the "
                   "file stayed closed.",
        "detail": [
            "By 30 June 1967 the press was reporting that Michalak's case was under Defence investigation amid a "
            "broader wave of Manitoba sightings. The June-to-November concentration produced enough reports that "
            "the RCMP, the RCAF and the NRC all received separate filings from different witnesses across different "
            "locations — not one unusual event but a cluster dense enough to generate institutional paperwork.",
            "The wave ran into a Condon Committee inquiry. The University of Colorado UFO project (1966–1968) was "
            "the official US review commissioned by the Air Force, and it corresponded with Canadian authorities "
            "about the Manitoba reports. The final Condon Report gave the Michalak case a full chapter; the broader "
            "wave appeared as context.",
            "By the following year Michalak was publicly alleging a cover-up, and editorials in Winnipeg papers "
            "were asking whether the government had released everything it held. The wave's significance to the "
            "Canadian file is partly forensic — it generated simultaneous multi-source filings — and partly "
            "political: it established the template for later public pressure on Ottawa to disclose what it knew.",
        ],
        "docs": [
            {"label": "LAC podcast - Falcon Lake investigation, part 1", "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-053.html"},
            {"label": "LAC podcast - part 2", "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-054.html"},
        ],
        "media": ["doc-falcon-lac-37024"],
    },
    {
        "slug": "baffin-island-2018", "title": "Baffin Island", "prov": "NU", "region": "North",
        "date": "2018-11-24", "display": "24 November 2018", "conf": "primary",
        "lat": 66.5, "lon": -61.25, "tag": "Airborne, official record",
        "summary": "A Nolinor Aviation Boeing 737-200 crew reported an unidentified object at 8:30 p.m. while "
                   "flying from Iqaluit toward the Mary River mine. Transport Canada logged it, advised NORAD, and "
                   "closed it as preliminary and unsubstantiated.",
        "detail": [
            "The filing offered the usual menu of explanations - weather balloon, meteor, rocket, or an "
            "unidentified flying object - and NORAD was notified, as procedure requires when a civilian pilot "
            "reports something at altitude.",
            "The flight was logged with no impact to operations. Transport Canada described the information as "
            "preliminary, unsubstantiated and subject to change, which is what an official record looks like when "
            "it stays inconclusive on purpose.",
            "Nunavut has no case in this index other than this one. That imbalance is the finding: the federal file "
            "is thickest where witnesses are densest, and a territory with almost no population has almost nothing "
            "in it.",
        ],
        "docs": [
            {"label": "Nunatsiaq - pilots spot possible UFO above Nunavut's northern Baffin Island", "url": "https://nunatsiaq.com/stories/article/65674pilots_spot_possible_ufo_above_nunavuts_northern_baffin_island/"},
            {"label": "Transport Canada - high-altitude object incidents", "url": "https://tc.canada.ca/en/binder/4-high-altitude-object-incidents"},
        ],
        "media": [],
    },
    {
        "slug": "montreal-1990", "title": "Bonaventure Hotel, Montreal", "prov": "QC", "region": "Quebec",
        "date": "1990-11-07", "display": "7 November 1990", "conf": "reported",
        "lat": 45.5, "lon": -73.57, "tag": "Multi-witness",
        "summary": "About forty people on a Montreal rooftop pool watched for three hours as eight to ten lights in "
                   "a ring projected bright rays around a round object, then drifted north. Air traffic control "
                   "recorded nothing.",
        "detail": [
            "The sighting ran from roughly 7:20 to 10:20 p.m. The object was described as a flattened metallic form "
            "some 540 metres across, with lights arranged in a circle on its perimeter.",
            "Wingers varied in intensity as the object moved, which is the detail investigators kept returning to: "
            "a wing-shaped craft banking should change the angle, and observers said it did not.",
            "Air traffic control confirmed no radar activity corresponding to the object. Several witnesses later "
            "appeared on CBC Television.",
            "It is one of the better-sourced Canadian cases outside the two 1967 events, and it sits in the "
            "hundreds-of-witnesses category rather than the single-witness category that dominates the archive.",
        ],
        "docs": [
            {"label": "Canadian Press — well-known Canadian UFO sightings retrospective (cites La Presse and CBC-TV coverage)", "url": "https://winnipeg.citynews.ca/2025/07/18/some-of-the-best-known-canadian-ufo-sightings-over-the-years/"},
            {"label": "Canadian UFO Survey 2025 (Ufology Research)", "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf"},
        ],
        "media": [],
    },
    {
        "slug": "yukon-1996", "title": "The row of lights", "prov": "YT", "region": "North",
        "date": "1996-12-11", "display": "11 December 1996", "conf": "reported",
        "lat": 60.72, "lon": -135.05, "tag": "Multi-site",
        "summary": "At least 31 people across four separate areas of the Yukon reported a row of lights in the sky, "
                   "several describing it as spacecraft-like, with others seeing it later from different places.",
        "detail": [
            "The distinguishing feature is dispersion: four separate groups, different locations, and later "
            "observations from further away - the kind of geometry that lets researchers reconstruct a track rather "
            "than a single anecdote.",
            "The Sky Canada Project report (2025) names this event in its historical survey — one of only a handful "
            "of civilian multi-witness Canadian cases mentioned by name in a federal document. Contemporary "
            "journalism from 1996 described the lights as a large structured object; later analysis proposed a "
            "re-entry of a Cosmos satellite booster as a candidate explanation, though some investigators rejected "
            "the geometry. No authoritative verdict has been published.",
            "Contemporary reporting is thin, and no original file has been read. The count of 31 comes from the "
            "Canadian Press retrospective, which is press rather than archive.",
        ],
        "docs": [
            {"label": "Canadian Press retrospective on well-known Canadian UFO sightings", "url": "https://winnipeg.citynews.ca/2025/07/18/some-of-the-best-known-canadian-ufo-sightings-over-the-years/"},
            {"label": "Sky Canada Project report - the same case in the federal record", "url": "https://www.science.gc.ca/site/science/sites/default/files/documents/sky-canada-report.pdf"},
        ],
        "media": [],
    },
    {
        "slug": "gander-1951", "title": "Gander", "prov": "NL", "region": "Atlantic",
        "date": "1951-02-10", "display": "10 February 1951", "conf": "partial",
        "lat": 48.95, "lon": -54.6, "tag": "Airborne",
        "summary": "A United States Navy aircraft bound for Iceland reported a near-collision with a large orange "
                   "circular object that, in the pilot's words, almost literally flew circles around it.",
        "detail": [
            "It is the earliest dated case in this index and it sits in the same place as the 1974 Gander "
            "encounters: the Gander terminal was, by 1951, the world's busiest transatlantic refuelling stop. "
            "Almost every piston-era flight between North America and Europe staged through Gander; the Royal "
            "Canadian Air Force maintained a base there from 1938 and the United States Air Force and Navy operated "
            "at both Gander and at Argentia on the Avalon Peninsula. The volume of military and commercial traffic "
            "made Gander uniquely likely both to generate airborne reports and to have radar infrastructure close "
            "enough to corroborate them.",
            "The report came from a US Navy crew, which means it would have entered American systems as well as "
            "Canadian ones. In early 1951 the US Air Force ran Project Grudge, the predecessor of Blue Book; a "
            "report of this kind from a Navy crew over Canadian airspace could land in Grudge files, in Navy Bureau "
            "of Aeronautics channels, or in both. The Canadian side of the record is a reference rather than a file "
            "anyone here has read directly.",
            "Sourcing is a published summary of a Blue Book-era report rather than the report itself. Treat the "
            "wording as indicative until the original is found. Project Blue Book records were digitised and are "
            "available through the National Archives at College Park; the specific Grudge-era file for a February "
            "1951 Navy sighting over Newfoundland would be the place to start. An ATI request to Library and "
            "Archives Canada for Newfoundland DND aviation files from 1951 is the parallel Canadian step.",
        ],
        "docs": [
            {"label": "LAC UFO database — query Newfoundland and Labrador records", "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q4=Nfld&interval=50&sk=0"},
            {"label": "Internet Archive — CanadaUFO collection (8,000-page mirror of the declassified Canadian file)", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": ["doc-gander-bluebook"],
    },
    {
        "slug": "shirley-bay-1954", "title": "Shirley's Bay", "prov": "ON", "region": "Central",
        "date": "1954-08-08", "display": "8 August 1954", "conf": "partial",
        "lat": 45.37, "lon": -75.9, "tag": "Instrument record",
        "summary": "Wilbert B. Smith's Project Magnet magnetometer at the Shirley's Bay observatory recorded a "
                   "sharp anomalous dip in Earth's magnetic field. Smith and two colleagues drove immediately to "
                   "the site; a 1,000-foot overcast made visual confirmation impossible. The Department of "
                   "Transport terminated the project within days.",
        "detail": [
            "Project Magnet was authorised in 1950 and run part-time by Department of Transport engineer Wilbert B. "
            "Smith from a small observatory at Shirley's Bay, west of Ottawa. By August 1954 the station was "
            "measuring gamma-ray flux, ionospheric signals and magnetometer readings. Smith's core hypothesis was "
            "that UFOs reduced Earth's magnetic field locally as a byproduct of propulsion — which is why a sharp "
            "dip was the event his instruments were designed to detect.",
            "On 8 August 1954 the magnetometer registered an anomalous dip of approximately 1,000 gamma — well "
            "outside the routine daily variation. Smith and two colleagues drove immediately to the observation "
            "point, arriving to find dense overcast with a ceiling of about 1,000 feet. Nothing was visible. The "
            "instrument record was real; the cause was never established.",
            "The Department of Transport formally terminated Project Magnet in the same month, citing a lack of "
            "concrete results. Smith's instrument logs, correspondence with American counterparts at the Naval "
            "Electronics Laboratory and the full dataset are held in the Library and Archives Canada collection and "
            "are among the most detailed primary documents in the federal UAP file. The LAC query for Ontario DND "
            "records returns Smith-era files.",
        ],
        "docs": [
            {"label": "LAC UFO database — query Ontario records", "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q4=ON&interval=50&sk=0"},
            {"label": "Internet Archive — CanadaUFO collection (8,000-page mirror of the declassified Canadian file)", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": ["doc-shirley-bay-magnet"],
    },
    {
        "slug": "new-brunswick-nuclear-2002", "title": "New Brunswick protected airspace", "prov": "NB", "region": "Atlantic",
        "date": "2002-02-14", "display": "14 February 2002", "conf": "reported",
        "lat": 45.85, "lon": -66.75, "tag": "Official record",
        "summary": "A CADORS report logged an unidentified aerial phenomenon over protected airspace in New "
                   "Brunswick — the kind of record that sits in a federal database and never gets analysed.",
        "detail": [
            "CADORS report 2002A0096 covers an incident on 14 February 2002 near protected airspace in the province "
            "of New Brunswick. The specific protected airspace designation matters: New Brunswick hosts the Point "
            "Lepreau Nuclear Generating Station on the Bay of Fundy and the CFB Gagetown army base, one of the "
            "largest in the country. Both create areas where airspace restrictions apply and where an unidentified "
            "aerial contact is taken more seriously than a sighting over open countryside.",
            "The pairing matters: this sits in the same CADORS series as the 2018 Baffin Island report and the 2013 "
            "Stephenville event. The three are separated by geography and fifteen years, but they share the same "
            "reporting pipeline — CADORS — and the same outcome: a preliminary, unsubstantiated record with no "
            "published follow-up analysis. That is what CADORS does. It logs occurrences. It does not investigate "
            "them.",
            "Coverage comes from The Walrus, which is mainstream journalism rather than the file itself. The report "
            "number is specific enough that an ATI request to Transport Canada or DND could retrieve the original "
            "filing. The Walrus citation is the only source that has named the report number publicly; the CADORS "
            "open data portal lists occurrences but not at a resolution that makes individual reports easily "
            "searchable by number.",
        ],
        "docs": [
            {"label": "The Walrus - the truth behind UFO sightings over Canada's nuclear facilities", "url": "https://thewalrus.ca/the-truth-behind-ufo-sightings-over-canadas-nuclear-facilities/"},
            {"label": "Transport Canada - CADORS Manual TP 4044", "url": "https://tc.canada.ca/en/aviation/aviation-publications/civil-aviation-daily-occurrence-reporting-system-cadors-manual-tp-4044"},
        ],
        "media": [],
    },
    {
        "slug": "prince-george-1969", "title": "Prince George", "prov": "BC", "region": "West",
        "date": "1969-01-01", "display": "1 January 1969", "conf": "partial",
        "lat": 53.92, "lon": -122.75, "tag": "Multi-witness",
        "summary": "Three unrelated witnesses in British Columbia reported a round object radiating a yellow-orange "
                   "light, apparently climbing from 2,000 to 10,000 feet in the late afternoon.",
        "detail": [
            "Three independent witnesses with no apparent connection to each other is the strongest part of this "
            "report. Prince George sits at the confluence of the Nechako and Fraser rivers in central British "
            "Columbia, roughly equidistant from Vancouver and the Yukon border; at the time it was the largest city "
            "in the BC Interior and a regional air traffic hub served by scheduled carriers and the RCAF's No. 2 "
            "Air Navigation School at nearby Dunmore. A round object climbing from 2,000 to 10,000 feet in a short "
            "window is a rate and profile inconsistent with known balloon behaviour.",
            "The NRC collection holds far more Ontario and Quebec reports than western ones, partly because "
            "population density drives both sightings and institutional reporting. British Columbia had no "
            "provincial body collecting UAP reports in 1969 and no standing instruction for police to file "
            "centrally. UFO*BC's history index is the most likely repository for original press accounts and any "
            "RCMP detachment correspondence from the period.",
            "Sourcing is thin and no original NRC or DND file has been located for this event. 1969 is the final "
            "year of the US Air Force's Project Blue Book, which closed December 1969; a BC sighting with named "
            "civilian witnesses could also appear in NRC's correspondence files for that year. UFO*BC maintains a "
            "separate history index for British Columbia material and is the most likely repository for the "
            "original press accounts.",
        ],
        "docs": [
            {"label": "Canadian UFO Survey 2025 (Ufology Research) — includes British Columbia reports by year", "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf"},
            {"label": "UFO*BC — British Columbia UFO history index", "url": "https://ufobc.ca/History/index.htm"},
        ],
        "media": [],
    },
    {
        "slug": "harbour-mille-2010", "title": "Harbour Mille", "prov": "NL", "region": "Atlantic",
        "date": "2010-01-25", "display": "25 January 2010", "conf": "reported",
        "lat": 47.57, "lon": -55.83, "tag": "Multi-witness",
        "summary": "Residents of Harbour Mille, Newfoundland — including an RCMP officer — watched what appeared to "
                   "be two or three luminous objects rise from Fortune Bay and climb into the night sky. The "
                   "Department of National Defence confirmed it had no explanation; suggested connections to French "
                   "naval activity in the region were officially denied.",
        "detail": [
            "Among the witnesses was an RCMP officer whose account gave the sighting official standing in the media "
            "record and in correspondence between the local MP and the Minister of National Defence. Multiple "
            "residents described two or three luminous objects ascending from or near Fortune Bay and climbing in "
            "an arc — a profile more consistent with a launch than with a horizontal sighting. The event lasted "
            "several minutes and was visible across different parts of the community.",
            "The Department of National Defence confirmed it had no information about any scheduled activity in the "
            "area. The Joint Rescue Coordination Centre Atlantic, which tracks military movements in the region, "
            "also had no record of an exercise. French naval vessels were operating in nearby waters; French "
            "authorities denied any connection to activity in the area.",
            "The case received national media coverage and produced correspondence in the House of Commons. No "
            "definitive explanation has been published. It sits at the boundary between civilian sighting and "
            "official response: too well-attested by named witnesses to dismiss and too poorly documented at "
            "primary source to grade above mainstream reporting. It is also the most recent Atlantic case in this "
            "index to have prompted a named government response.",
        ],
        "docs": [
            {"label": "CBC News — Newfoundland-Labrador — Harbour Mille sighting, January 2010", "url": "https://www.cbc.ca/news/canada/newfoundland-labrador/harbour-mille-residents-report-mystery-missiles-1.900225"},
            {"label": "Internet Archive — CanadaUFO collection (8,000-page mirror of the declassified Canadian file)", "url": "https://archive.org/details/CanadaUFO"},
        ],
        "media": [],
    },
]

# ----------------------------------------------------------------- 3. timeline
TIMELINE = [
    ("1947", "Project Sign era begins", "The first modern sighting wave reaches Canada. Wartime security apparatus in both Canada and the United States is already watching the sky."),
    ("1950", "Project Magnet starts", "The Department of Transport lets engineer Wilbert Smith research, part time, whether UFOs could ride Earth's magnetic field. Smith later sets up a UFO observatory outside Ottawa and launches a balloon over the city to watch for reports. The project is terminated in 1954."),
    ("1952", "Project Second Storey", "The Defence Research Board forms a committee to look at flying saucers crossing Canadian territory as reported by the armed services. It is chaired by the NRC astronomer Dr. Peter Millman."),
    # The two entries below are the ones whose citations could not be confirmed.
    # Both events are real and are described in the Sky Canada Project report, but
    # neither the "JANAP 146(C)" designation nor the "24 November 1957" document
    # date appears in it, and neither could be traced to a primary source here.
    # Kept, with the gap stated, rather than quietly upgraded into a citable fact.
    ("1954", "A standing reporting instruction", "Joint Chiefs of Staff issue communication instructions for reporting vital intelligence sightings from airborne and waterborne sources - the ancestor of the mandatory pilot reports that run for decades. Secondary sources date this instruction to 1954; the designation usually given for it, JANAP 146(C), could not be confirmed against a primary document here."),
    ("1957", "The federal file opens", "One of the earliest documents in the National Defence UFO file is dated to the mid-1950s; a commonly cited date is 24 November 1957, which this project could not confirm against a primary document. The Library and Archives Canada collection runs from 1947 to the early 1980s, about 9,500 digitized documents."),
    # "Officially unexplained" is a claim about a government finding, and only
    # one of the two has one. Library and Archives Canada's own podcast says the
    # Department of National Defence "identifies the Falcon Lake incident as
    # unsolved" (episode 54, 29 May 2019). For Shag Harbour no such statement
    # was found in the primary record, so the sentence does not make one.
    ("1967", "Two cases that stuck", "20 May, Falcon Lake, Manitoba: Stefan Michalak is burned by a disc. 4 October, Shag Harbour, Nova Scotia: an object goes into the water and is never found. Defence still identifies the Falcon Lake case as unsolved, and has never said the same about Shag Harbour."),
    ("1967", "The NRC takes over", "On the recommendation of the Minister of National Defence, responsibility for UFO reports transfers to the National Research Council, which runs the file into the 1990s."),
    ("1970", "Maritime reports accumulate", "An RCMP report on a Halifax County sighting of 9 December 1970 lands in the NRC's Herzberg Institute file - one of many Atlantic records that were filed and then forgotten."),
    ("1974", "Gander", "Two nights of airborne encounters over Newfoundland, with a Cessna at 5,000 ft and a Capital Airlines DC-8 both reporting an object; the file is copied to the NRC's Upper Atmosphere Research Section in Ottawa."),
    ("1978", "The Labrador run", "Reports move up the Labrador coast through late 1978 - Clarenville, Gander, St. Anthony - with police and radar involved in at least one of them."),
    ("1990", "Montreal: forty witnesses at the Bonaventure", "On 7 November 1990, roughly forty people on the rooftop pool of the Bonaventure Hotel watched for three hours as eight to ten lights in a ring projected beams downward. Air traffic control confirmed no radar contact. Several witnesses were professionals and journalists. It is one of the better-sourced Canadian civilian cases outside the two 1967 events."),
    ("1990s", "The file closes", "NRC collection ends. For decades there is no federal body collecting public UAP reports at all, and pilots still file mandatory occurrence reports into CADORS with no analysis."),
    ("1996", "Yukon: a row of lights", "At least 31 people in four separate locations across the Yukon reported a row of lights — described by several witnesses as a structure — on the same December night in 1996. The Sky Canada Project report names it among Canada's notable historical encounters. Contemporary documentation is thin; Chris Rutkowski covered it in his survey records."),
    ("2001", "CBC marks the 34th year at Shag Harbour", "CBC produces the first substantial television documentary revisiting the 1967 Shag Harbour case, interviewing first responders and the researcher who had been tracking the file for decades. It is the beginning of an annual cycle of Shag Harbour coverage that runs through 2017 and beyond — the case becoming more prominent in the archive as the original witnesses age."),
    ("2010-01", "Harbour Mille: objects over Fortune Bay", "On 25 January 2010, an RCMP officer and other Harbour Mille residents watch two or three luminous objects rise from Fortune Bay and climb into the night sky. The DND confirms it has no information; French naval presence in the area is raised and denied. The case prompts House of Commons correspondence and receives national media coverage."),
    ("2010-2019", "CIRVIS", "Vital-information sighting reports continue to be filed by pilots, air traffic controllers and crews, and are released as a ten-year compilation in 2021 through an access-to-information request."),
    ("2017", "North Atlantic CIRVIS reports", "The 2010–2019 CIRVIS compilation (released by ATI in 2021) includes a cluster of vital-information sighting reports relayed through JRCC Halifax between 2016 and 2018. At least one involved a Lynx helicopter crew reporting an unidentified contact; the incident is in the same file as the Stephenville 2013 event. No analysis was published."),
    ("2019", "Library and Archives Canada publishes the podcast", "The LAC Discover podcast runs a two-part episode on the Falcon Lake case with Stan Michalak, Chris Rutkowski and Palmiro Campagna, drawing directly on the archived files."),
    ("2023-02-11", "Yukon", "NORAD downs an object at 40,000 feet over central Yukon after Canadian and US aircraft are scrambled. A third interception in a week; the RCMP recovers debris."),
    ("2024-11-28", "Question 3227", "MP Larry Maguire tables a written question asking how many unidentified objects have been tracked since January 2023, referring to the Yukon intercept as \"UAP 23\"."),
    ("2025-06", "Sky Canada Project", "The Office of the Chief Science Advisor publishes Management of Public Reporting of Unidentified Aerial Phenomena in Canada - 59 pages, 14 recommendations, and a recommendation that a federal department be named to hold the file."),
    ("2026", "The question goes unanswered", "Written Question 3227, on the Yukon intercept, sat unanswered until the 44th Parliament dissolved. The Library of Parliament now marks it as historical information the government is no longer required to answer."),
    ("2026-07", "Sixty years, still a visitor centre", "The Shag Harbour UFO Incident Society keeps the interpretive centre on Highway 3 open, and the case still draws an annual gathering. The first caller, Laurie Wickens, died in 2026 at 76."),
    ("2026-06", "Written Question 1320", "MP asks for a five-year breakdown of UAP incidents in Canada — by month, with location, summary and cause. Question 1320 was tabled 15 June 2026 in the 45th Parliament. Where Question 3227 asked about the Yukon intercept, this one asks for the full dataset. No answer has been filed."),
    ("2026", "The United States acts; Canada does not", "The US DoD's All-domain Anomaly Resolution Office (AARO), established July 2022, published its UAP Historical Record Report in two volumes in 2024, covering reported encounters from 1945 to 2024. The UAP Disclosure Act (December 2023) authorises further declassification of federal records. No Canadian equivalent has followed: the Sky Canada Project's first recommendation — name a federal department to hold the file — remains unimplemented.", True),
]

# ------------------------------------------------------------------ 4. media
MEDIA = [
    {"id": "cbc-shag-2017-history", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.4315042?autoplay=0",
     "title": "The history of the Shag Harbour UFO incident", "publisher": "CBC News", "date": "30 September 2017",
     "len": "3:27", "pos": "On 4 Oct. 1967, multiple witnesses reported bright lights that then disappeared into the ocean. Witnesses suspected a plane crash; nothing was ever found."},
    {"id": "cbc-shag-2017-archive", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.4125558?autoplay=0",
     "title": "The Shag Harbour UFO mystery", "publisher": "CBC (from the archives, Rob Gordon)", "date": "20 May 2017",
     "len": "2:02", "pos": "A period news report on the 1967 incident and the search that followed it."},
    {"id": "cbc-shag-2001", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.3593065?autoplay=0",
     "title": "The 1967 Shag Harbour UFO incident revisited", "publisher": "CBC, Canada Now (archives)", "date": "4 June 2001",
     "len": "1:50", "pos": "Coverage from the year Canada Post commemorated the event with a stamp - which is how the file entered the national memory."},
    {"id": "cbc-shag-2010a", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.1784248?autoplay=0",
     "title": "Shag Harbour UFO mystery", "publisher": "CBC News", "date": "3 August 2010", "len": "2:40",
     "pos": "Retrospective on the case and the controversy around it."},
    {"id": "cbc-shag-2010b", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.1784194?autoplay=0",
     "title": "Shag Harbour Mystery", "publisher": "CBC News", "date": "3 August 2010", "len": "1:50",
     "pos": "Short retrospective segment."},
    {"id": "cbc-falcon-1983", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.3589960?autoplay=0",
     "title": "The Falcon Lake incident: Canada's famous UFO encounter in 1967", "publisher": "CBC, Take 30 (archives)", "date": "aired 21 February 1983",
     "len": "3:28", "pos": "Manitoba UFO researcher Edward Barker describes Stefan Michalak's sighting, sixteen years after the fact, on a national talk show."},
    {"id": "cbc-nb-drone", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.2817983?autoplay=0",
     "title": "Drone encounters", "publisher": "CBC News", "date": "June 2012", "len": "2:31",
     "pos": "The conventional explanation, broadcast alongside the Saint John sighting it explained."},
    {"id": "cbc-nb-fredericton", "kind": "cbc", "src": "https://www.cbc.ca/player/play/video/1.6933942?autoplay=0",
     "title": "Are aliens walking around New Brunswick's capital city?", "publisher": "CBC News, Fredericton", "date": "July 2023",
     "len": "2:15", "pos": "A regional UAP story in the week the US Congress held its first UAP hearing - a useful record of how the cycle is actually driven."},
    {"id": "yt-shag-full", "kind": "yt", "src": "https://www.youtube.com/embed/mPbDa5D7IUE",
     "title": "The Shag Harbour UFO Incident - Full Documentary", "publisher": "Ocean Digital Entertainment", "date": "11 September 2015",
     "len": "long form", "pos": "Canadian documentary on the incident, drawing on the Coast Guard, RCMP and Armed Forces investigations. Includes researcher Chris Styles, who was a witness that night."},
    {"id": "yt-shag-4k", "kind": "yt", "src": "https://www.youtube.com/embed/AffaetLkx2U",
     "title": "Canada's famous officially investigated UFO incident | Shag Harbour", "publisher": "Exploring with Wade", "date": "2019",
     "len": "long form", "pos": "Retrospective video essay on the file and what officials did and did not conclude."},
    {"id": "yt-falcon-full", "kind": "yt", "src": "https://www.youtube.com/embed/Hx968LHEXiY",
     "title": "The Falcon Lake Incident | Full Documentary", "publisher": "Mediatime Network", "date": "3 March 2024",
     "len": "long form", "pos": "Documentary treatment of the Michalak encounter and the investigations it triggered."},
    {"id": "img-yukon-uap23", "kind": "img", "src": "assets/media/yukon-2023-dnd-object.jpg",
     "title": "The DND image of the object (UAP 23)", "publisher": "Department of National Defence (Canada)", "date": "25 September 2024",
     "len": "", "pos": "The Department of National Defence's targeting image of the cylindrical object, released under an Access to Information request and published by CTV News."},
    {"id": "doc-gander-bluebook", "kind": "doc", "src": "assets/media/gander-1951-blue-book-file.pdf",
     "title": "Project Blue Book case file - Gander, 10 February 1951", "publisher": "U.S. Air Force / NARA (Project Blue Book)", "date": "10 February 1951",
     "len": "18 pages", "pos": "The complete case file: record card, seven crew statements signed 10 February 1951, and NEAC teletypes. Public domain - U.S. federal government records."},
    {"id": "doc-falcon-lac-37024", "kind": "doc", "src": "https://www.collectionscanada.gc.ca/databases/ufo/001057-119.01-e.php?&isn_id_nbr=37024&page_id_nbr=8252&record_id=37024-8252-6295&interval=50",
     "title": "RCMP investigation records - Falcon Beach, 20 May 1967", "publisher": "Library and Archives Canada (RCMP file, ISN 37024)", "date": "20 May 1967",
     "len": "", "pos": "The RCMP investigation records of the Michalak incident in LAC's UFO database - the records the 1967 Falcon Lake wave case is built around."},
    {"id": "doc-clarenville-lac-4708", "kind": "doc", "src": "https://www.collectionscanada.gc.ca/databases/ufo/001057-119.01-e.php?&isn_id_nbr=4708&page_id_nbr=2403&record_id=4708-2403-8615&interval=50",
     "title": "Non-meteoric sighting file - Clarenville, 12 October 1978", "publisher": "Library and Archives Canada (Herzberg Institute file, ISN 4708)", "date": "12 October 1978",
     "len": "", "pos": "The Clarenville entries in the Herzberg Institute of Astrophysics reports on non-meteoric sightings, in LAC's UFO database."},
    {"id": "doc-shirley-bay-magnet", "kind": "doc", "src": "https://www.collectionscanada.gc.ca/ufo/002029-1400-e.html",
     "title": "Shirley's Bay, Ontario - Project Magnet, 1952", "publisher": "Library and Archives Canada (Canada's UFOs collection)", "date": "1952",
     "len": "", "pos": "LAC's file on the Shirley's Bay station: RG 24, acc. 83-84/167, box 7523, file DRBS 3800-10-1, pt. 1."},
]

# LAC Discover podcast episodes. The `note` fields used to live only in
# media.html's hand-written cards, so the JSON that data.html and llms.txt both
# advertise as the machine-readable source carried none of the substance -- two
# titles, two durations, two URLs. media.html now renders these instead.
PODCASTS = [
    {"id": "lac-053", "title": "UFOs at LAC: The Falcon Lake incident, part 1", "len": "1:02:17", "size": "58 MB",
     "published": "15 May 2019",
     "org": "Library and Archives Canada",
     "case": "falcon-lake",
     "note": ("The background: the visit to the site, Michalak's 40-page 1967 manuscript, and what the "
              "archive actually holds — RCMP and RCAF files, US Air Force and Condon Committee material, "
              "Mayo Clinic records, and the correspondence that followed."),
     "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-053.html"},
    {"id": "lac-054", "title": "UFOs at LAC: The Falcon Lake incident, part 2", "len": "59:22", "size": "54 MB",
     "published": "29 May 2019",
     "org": "Library and Archives Canada",
     "case": "falcon-lake",
     "note": ("The evidence and the investigation: the RCMP officers who could not take Michalak back to the "
              "site, the 1967–68 medical and military findings, and LAC's own conclusion: that the Department "
              "of National Defence still identifies the case as unsolved."),
     "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-054.html"},
]

# ------------------------------------------------------- 5. open-data endpoints
ENDPOINTS = [
    {"name": "Open Government Data Catalogue (CKAN API)", "org": "Government of Canada",
     "url": "https://open.canada.ca/data/api/3/action/package_search?q=UFO",
     "note": "Live JSON. Every dataset on open.canada.ca is queryable. Swap the q= term.",
     "examples": ["?q=UFO", "?q=%22unidentified%20aerial%20phenomena%22", "?q=CADORS"]},
    {"name": "CADORS occurrence data, Open Government Portal", "org": "Transport Canada",
     "url": "https://open.canada.ca/data/en/dataset/a348c1d1-2392-4595-b5e2-c6a244a7e87f",
     "note": "The bulk Civil Aviation Daily Occurrence Reporting System data, as CSV, with field metadata. No UFO filter — occurrence type has to be read out of the rows. The only machine-readable file on this list that contains Canadian aviation occurrences at scale.",
     "examples": ["occurrence information CSV", "occurrence event information CSV"]},
    {"name": "Library and Archives Canada - Canada's UFOs", "org": "Library and Archives Canada",
     "url": "https://www.canada.ca/en/library-archives/collection/research-help/science-technology/ufos.html",
     "note": "Scope page: four origin departments, 1947 to the early 1980s, about 9,500 digitized documents, and "
             "the searchable fields.",
     "examples": ["Department of National Defence", "Department of Transport", "National Research Council", "Royal Canadian Mounted Police"]},
    {"name": "LAC UFO database - browse by department", "org": "Library and Archives Canada",
     "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q7=National+Research+Council&interval=50&sk=0",
     "note": "The live index. The q7 term is the record group; sk pages through results.",
     "examples": ["q7=Department+of+National+Defence", "q7=Royal+Canadian+Mounted+Police", "q7=Department+of+Transport"]},
    {"name": "LAC UFO database - browse by province", "org": "Library and Archives Canada",
     "url": "https://www.collectionscanada.gc.ca/databases/ufo/001057-110.01-e.php?q4=NB&sk=0",
     "note": "q4 filters by province or territory. NB, NS, NL, PE all return records.",
     "examples": ["q4=NS", "q4=ON", "q4=Nfld"]},
    {"name": "LAC research guide - 1967 Shag Harbour sighting", "org": "Library and Archives Canada",
     "url": "https://recherche-research.bac-lac.gc.ca/eng/public/list/43130",
     "note": "Curated path to the Shag Harbour material, including RG 77 volume and microfilm references.",
     "examples": ["ISN 37024 - Lower Shag Harbour, NS", "National research - Radio and Electrical Engineering Division - Unidentified flying object"]},
    {"name": "CanVec administrative boundaries (FTP, zip)", "org": "Natural Resources Canada",
     "url": "https://ftp.maps.canada.ca/pub/nrcan_rncan/vector/canvec/shp/Admin/canvec_15M_CA_Admin_shp.zip",
     "note": "The shapefile this site's map is drawn from: 15 m Admin theme, geo_political_region_2, under the "
             "Open Government Licence - Canada. 634 KB. Plain HTTP directory listing at the parent path.",
     "examples": ["canvec_1M_...zip (11.6 MB, higher detail)", "canvec_5M_...zip", "canvec_15M_...zip (634 KB)"]},
    {"name": "CanVec on the Open Government Portal", "org": "Natural Resources Canada",
     "url": "https://open.canada.ca/data/dataset/306e5004-534b-4110-9feb-58e3a5c3fd97",
     "note": "Catalogue record, licence and citation for the same dataset."},
    {"name": "Sky Canada Project - report page", "org": "Office of the Chief Science Advisor",
     "url": "https://science.gc.ca/site/science/en/office-chief-science-advisor/sky-canada-project",
     "note": "Landing page for the June 2025 federal report on UAP reporting in Canada."},
    {"name": "Sky Canada Project - report in full text (HTML)", "org": "Office of the Chief Science Advisor",
     "url": "https://science.gc.ca/site/science/en/office-chief-science-advisor/sky-canada-project/management-public-reporting-unidentified-aerial-phenomena-canada",
     "note": "The whole report as HTML, including all fourteen recommendations, the five named gaps and the CSA's message. The easiest of the three to cite from."},
    {"name": "Sky Canada Project - full report (59 pp, PDF)", "org": "Office of the Chief Science Advisor",
     "url": "https://www.science.gc.ca/site/science/sites/default/files/documents/sky-canada-report.pdf",
     "note": "ISBN 978-0-660-78645-2. Fourteen recommendations, the history of federal reporting, and the 2023-2024 consultation."},
    {"name": "Government of Canada Publications catalogue entry", "org": "Public Services and Procurement",
     "url": "https://publications.gc.ca/site/eng/9.954480/publication.html",
     "note": "Bibliographic record with MARC formats."},
    {"name": "House of Commons - Written Question 3227 (Yukon object, 2023)", "org": "Parliament of Canada",
     "url": "https://www.ourcommons.ca/written-questions/44-1/q-3227",
     "note": "Tabled 28 November 2024 by MP Larry Maguire. Asks how many unidentified objects were tracked since 1 "
             "January 2023. No answer on file at time of writing.",
     "examples": ["Yukon shootdown - 11 February 2023"]},
    {"name": "House of Commons - Written Question 1320 (five-year breakdown, 2026)", "org": "Parliament of Canada",
     "url": "https://www.ourcommons.ca/written-questions/45-1/q-1320",
     "note": "Asked 15 June 2026 for UAP incidents in Canada by month with location, summary and cause."},
    {"name": "Department of National Defence — ATIP Office", "org": "Department of National Defence",
     "url": "https://www.canada.ca/en/department-national-defence/services/access-to-information.html",
     "note": "DND's own ATIP page. For RG 24 records (the main UFO series), DND is the originating institution even "
             "though the documents are physically held by Library and Archives Canada. An ATI request naming a "
             "specific RG 24 accession number, box and file goes to DND's ATIP office, not LAC's.",
     "examples": ["RG 24 - microfilm reel T-3291", "Target detection - Search - Flying saucers - General"]},
    {"name": "NORAD — history and mandate (Canadian component)", "org": "Department of National Defence",
     "url": "https://www.canada.ca/en/department-national-defence/services/operations/military-operations/north-american-aerospace-defence-command.html",
     "note": "NORAD is a bi-national Canada–United States command responsible for aerospace warning and control. "
             "The February 2023 Yukon intercept was a NORAD operation; the Canadian Armed Forces component (RCAF) "
             "provided the responding aircraft. Post-2023 intercepts are the most recent examples of the reporting "
             "pipeline described in the Sky Canada Project.",
     "examples": ["Yukon shootdown - 11 February 2023"]},
    {"name": "National Security and Intelligence Committee of Parliamentarians — annual reports", "org": "Parliament of Canada",
     "url": "https://www.canada.ca/en/national-security-intelligence-committee-parliamentarians.html",
     "note": "NSICOP reviews national security and intelligence activities, including classified material that is "
             "not otherwise publicly disclosed. The committee has not published a specific UAP chapter, but its "
             "reports cover NORAD and airspace security in a classified annex. Worth monitoring as the most likely "
             "parliamentary body to receive a classified UAP briefing.",
     "examples": []},
    {"name": "House of Commons - all written questions on UFOs", "org": "Parliament of Canada",
     "url": "https://www.ourcommons.ca/written-questions/questions?parlsession=44-1&text=topic%3A%22Unidentified+flying+object%22&view=list",
     "note": "Searchable index of the parliamentary paper trail."},
    {"name": "LAC Discover podcast (Falcon Lake, two parts)", "org": "Library and Archives Canada",
     "url": "https://www.canada.ca/en/library-archives/collection/engage-learn/podcasts/discover/episode-053.html",
     "note": "Interviews with Stan Michalak, Chris Rutkowski and Palmiro Campagna, drawn from the archived files.",
     "examples": ["The Falcon Lake incident, part 1 (1:02:17)", "part 2 (59:22)"]},
    {"name": "Internet Archive - CanadaUFO collection", "org": "Internet Archive",
     "url": "https://archive.org/details/CanadaUFO",
     "note": "An 8,000-page mirror of the declassified Canadian file, filed under original government file numbers. Useful for download; provenance is LAC to NetContents to a 2021 scan."},    {"name": "The 2025 Canadian UFO Survey (Ufology Research)", "org": "Ufology Research",
     "url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf",
     "note": "The successor to the Canadian UFO Survey after ufologyresearch.ca went offline. 26 pages: 1,052 Canadian reports in 2025, and a five-way split of conclusions."},
    # The card used to claim this article carried a CADORS pilot-report count of
    # "at least 17" for 2023 "with 11 more from 2022", and to say the Sky Canada
    # Project report cites it. Neither is true. The report's footnote 25 is a bare
    # ctvnews.ca/sci-tech/ section index, and the report's own sentence is that
    # UAP sightings are "about 0.08% of all incidences reported by pilots" -- it
    # gives no count. The article itself is about at least three flights over
    # Quebec on 12 February 2023, obtained with air traffic control audio.
    {"name": "CTV News - unusual lights over Quebec, February 2023", "org": "CTV News",
     "url": "https://www.ctvnews.ca/sci-tech/article/multiple-flights-reported-strange-lights-in-the-sky-over-quebec-during-one-day-in-2023/",
     "note": "Daniel Otis, 26 January 2024. At least three flights reported lights high above the flight path early on 12 February 2023, from air traffic control audio. The closest thing to a published count of pilot-reported UAPs in Canada; the Sky Canada Project report cites a section index rather than this article, and gives only the ratio, not a number."},
    {"name": "Transport Canada - high-altitude object incidents", "org": "Transport Canada",
     "url": "https://tc.canada.ca/en/binder/4-high-altitude-object-incidents",
     "note": "The civil aviation guidance page for objects encountered at altitude - the closest thing Canada has "
             "to a UAP reporting procedure.",
     "examples": ["Baffin Island - 24 November 2018"]},
    {"name": "Transport Canada - CADORS Manual TP 4044", "org": "Transport Canada",
     "url": "https://tc.canada.ca/en/aviation/aviation-publications/civil-aviation-daily-occurrence-reporting-system-cadors-manual-tp-4044",
     "note": "What CADORS collects, who files, and how occurrence reports are handled."},
    {"name": "NUFORC - Canadian report index by province", "org": "National UFO Reporting Center (US)",
     "url": "https://nuforc.org/subndx/?id=lNB",
     "note": "A civilian US reporting centre's index of Canadian cases. Blocks non-browser clients; NB shows 229 entries, NS 257, NL 63, PE 28, MB 270, ON 2,732, QC 476, AB 779."},
    {"name": "Shag Harbour UFO Incident Society - visitor centre", "org": "Shag Harbour UFO Incident Society",
     "url": "https://www.shagharbourincident.ca/plan-your-visit/",
     "note": "The interpretive centre on Highway 3, and a live annual gathering. Sixty years on, the case is still "
             "generating visitors.",
     "examples": ["Shag Harbour - 4 October 1967"]},
    {"name": "CBC Terms of Use", "org": "CBC / Radio-Canada",
     "url": "https://cbc.radio-canada.ca/en/vision/governance/terms-of-use-digital-services",
     "note": "The rightsholder's own terms for the news footage linked on the media page."},

]


# Ufology Research's Canadian UFO Survey. This block is the single source for
# every survey figure on the site: index.html renders the cards from it, and
# llms.txt advertises it. ufologyresearch.ca no longer resolves, so the current
# edition is served from the publisher's document host.
#
# Every number here was read out of the 2025 edition PDF itself. Two figures had
# to be corrected against it, and a comment in this file had claimed they were
# already right:
#
#   probable / insufficient -- the PDF says "about 34 percent" and "about 46
#     percent". This block carried 33.46 and 46.29: two decimal places the
#     document does not contain anywhere. A comment here used to assert they had
#     been "verified against the PDF, which rounds the last two". That was false,
#     which is why the two figures are now integers and say "about".
#   catalogued_total -- the PDF says "more than 26,000 ... during the past 35
#     years". The 24,000 here was Sky Canada's figure as at 2025, which reflects
#     2023 data rather than the 2025 edition.
#
# The year table in the PDF covers 2018-2025 only, so "the biggest year since
# 2020" is checkable against it and a rank across the full 1989-2025 series is
# not. An earlier version of this comment called 2025 "the fifth highest on
# record"; nothing here can support that, so it is gone.
SURVEY = [
    {"year": "2012", "reports": 1982, "note": "The record for the survey's history."},
    {"year": "2013", "reports": 1180},
    {"year": "2014", "reports": 1021},
    {"year": "2015", "reports": 1268},
    {"year": "2016", "reports": 1131},
    {"year": "2017", "reports": 1101},
    {"year": "2018", "reports": 937},
    {"year": "2019", "reports": 849},
    {"year": "2020", "reports": 1243},
    {"year": "2021", "reports": 722},
    {"year": "2022", "reports": 768},
    {"year": "2023", "reports": 570, "note": "The figure the Sky Canada Project report cites."},
    {"year": "2024", "reports": 1008, "unexplained_pct": 3.77, "explained_pct": 14,
     "note": "Fewer than four per cent unexplained."},
    # unexplained_pct, explained_pct and long_run_unexplained_pct are the
    # survey's own two-decimal figures. probable and insufficient are the ones
    # it only reports as "about 34 percent" and "about 46 percent".
    {"year": "2025", "reports": 1052, "unexplained_pct": 3.42, "explained_pct": 16.83,
     "probable_pct": 34, "insufficient_pct": 46,
     "long_run_unexplained_pct": 10.22,
     "long_run_years": 35,
     "nocturnal_pct": 50.24,
     "top_shape": "point source of light",
     "top_shape_pct": 52,
     "disc_reports": 52,
     "avg_duration_min": 47,
     "prev_avg_duration_min": {"2024": 36, "2023": 16, "2022": 13},
     "by_province": {"ON": 307, "QC": 210, "BC": 131},
     "note": ("One report every eight hours, and the biggest year since 2020. 36 of the 1,052 were "
              "unexplained, against a 10.22% average over the preceding 35 years. The survey's own "
              "caveat: a report of 'unknown' does not imply alien visitation.")},
]

# The series runs since 1989. The 2025 edition says "more than 26,000 Canadian
# UFO reports have been catalogued during the past 35 years".
SURVEY_META = {
    "publisher": "Ufology Research",
    "series_url": "https://img1.wsimg.com/blobby/go/c23c8b29-268f-4742-a45e-2dba156b0e52/Final%20-%20The%202025%20Canadian%20UFO%20Survey.pdf",
    "since": 1989,
    "catalogued_total": 26000,
}

if __name__ == "__main__":
    build_geometry()
    w_pretty("cases.json", CASES)
    # The fourth tuple element marks the single live entry; the renderer used
    # to infer it from the year, which lit up every 2026 row at once.
    w_pretty("timeline.json", [({"year": y, "title": ti, "body": b} if len(row) == 3
                                else {"year": y, "title": ti, "body": b, "now": True})
                               for row in TIMELINE for y, ti, b in [row[:3]]])
    w("media.json", MEDIA)
    w("podcasts.json", PODCASTS)
    w_pretty("endpoints.json", ENDPOINTS)
    w("survey.json", {"meta": SURVEY_META, "years": SURVEY})
    print("done")
