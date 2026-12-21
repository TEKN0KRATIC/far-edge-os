"""Builds the map page's list of places to search, from GeoNames' list of world cities.

    python3 places.py <folder> <output.json>

The folder holds three files from https://download.geonames.org/export/dump/ :
cities15000.zip (every town of 15,000 people or more, about 34,000 places),
admin1CodesASCII.txt (region names) and countryInfo.txt (country names).

Parts of a city named after it ("Zürich (Kreis 11)") are left out; parts with names of their
own (Kowloon, Brooklyn) stay.

The output is compact JSON the map page loads when someone first searches:
    {"source": ..., "licence": ..., "places": [[name, other name, lat, lon, region, country], ...]}
largest places first, so the first matches shown are the likeliest. "Other name" is the
name in plain letters (Zurich for Zürich) when it differs, so it can be typed on any keyboard.

GeoNames data is CC BY 4.0: the attribution travels in the file and is shown on the page.
Standard library only. Malformed lines are skipped; a file that is not what it should be
stops the build, and the previous list is kept.
"""
import io
import json
import os
import sys
import zipfile

MAX_PLACES = 60000           # cities15000 has about 34,000; anything far beyond that is not the file we expect
MAX_BYTES = 50_000_000       # the unzipped file is about 7 MB


def regions(path):
    names = {}
    with open(path, encoding="utf-8") as f:
        for line in f.readlines(MAX_BYTES):
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2 and "." in parts[0]:
                names[parts[0]] = parts[1][:80]
    return names


def countries(path):
    names = {}
    with open(path, encoding="utf-8") as f:
        for line in f.readlines(MAX_BYTES):
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 5 and len(parts[0]) == 2:
                names[parts[0]] = parts[4][:80]
    return names


def cities(path):
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("cities15000.txt")
        if info.file_size > MAX_BYTES:
            raise ValueError("cities15000.txt is far larger than expected")
        with z.open(info) as raw:
            for line in io.TextIOWrapper(raw, encoding="utf-8"):
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 15:
                    continue
                try:
                    lat, lon, people = float(parts[4]), float(parts[5]), int(parts[14] or 0)
                except ValueError:
                    continue
                if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not parts[1].strip():
                    continue
                yield parts[1].strip()[:100], parts[2].strip()[:100], lat, lon, parts[8], parts[10], people, parts[7]


def numbered_district(name, cities_here):
    """True for a part of a city named after the city ("Zürich (Kreis 11)"): the city itself is listed,
    and twenty of these would crowd it out. Parts with names of their own (Kowloon, Brooklyn) stay."""
    if " (" not in name:
        return False
    return name.split(" (", 1)[0] in cities_here


def build(folder, min_regions=1000, min_countries=200):
    region, country = regions(os.path.join(folder, "admin1CodesASCII.txt")), countries(os.path.join(folder, "countryInfo.txt"))
    # A captive portal's page or a cut-off download reads as almost nothing: refuse it rather than
    # replace a good list with one that has no region or country names.
    if len(region) < min_regions or len(country) < min_countries:
        raise ValueError(f"{len(region)} regions and {len(country)} countries: not the files expected")
    rows = sorted(cities(os.path.join(folder, "cities15000.zip")), key=lambda r: -r[6])
    if not 1000 <= len(rows) <= MAX_PLACES:
        raise ValueError(f"{len(rows)} places: not the file expected")
    whole = {}
    for name, _, _, _, cc, _, _, kind in rows:
        if kind != "PPLX":
            whole.setdefault(cc, set()).add(name)
    places = [[name, plain if plain != name else "", round(lat, 4), round(lon, 4),
               region.get(f"{cc}.{a1}", ""), country.get(cc, cc)]
              for name, plain, lat, lon, cc, a1, _, kind in rows
              if not (kind == "PPLX" and numbered_district(name, whole.get(cc, ())))]
    return {"source": "GeoNames, cities of 15,000 people or more (https://www.geonames.org/)",
            "licence": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)", "places": places}


def main():
    if len(sys.argv) != 3:
        sys.exit("Usage: places.py <folder> <output.json>")
    data = build(sys.argv[1])
    tmp = sys.argv[2] + ".new"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())            # on the drive before it takes the name, so a power cut leaves the old list
        os.chmod(tmp, 0o644)
        os.replace(tmp, sys.argv[2])
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    print(f"{len(data['places'])} places")


if __name__ == "__main__":
    main()
