"""
Synthetic data generator for the Utility Programme Analytics project.

Creates the raw source tables described in docs/schema.md and writes them
as CSV files to the data/ folder. All data is fictional.

The data is deliberately messy in places (duplicates, bad dates, inconsistent
text) so that the dbt staging layer and tests have real problems to catch.
Every injected problem is listed in docs/data_quality_issues.md.

Run from the repo root:
    python generator/generate.py
Options:
    python generator/generate.py --lengths 3000 --seed 7 --out data
"""

import argparse
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd


# ---------------------------------------------------------------------------
# Settings: change these to shape the data
# ---------------------------------------------------------------------------

PROGRAMME_START = date(2025, 4, 7)   # a Monday, start of financial year 2025/26
PROGRAMME_END = date(2026, 3, 31)    # anything after this date hasn't happened yet

METRES_PER_PERSON_DAY = 120
DAILY_VARIATION = (0.8, 1.2)
BLOCKAGE_CLEARED_FIRST_TIME = 0.85      # chance a clean clears the blockage
MAX_CLEAN_CYCLES = 3                    # give up modelling after 3 cleans
SHARE_OF_LENGTHS_NEEDING_ACCESS = 0.35  # lengths where a property visit is needed

# Rates of deliberate data problems (see docs/data_quality_issues.md)
RATE_DUPLICATE_RETURN = 0.02
RATE_CORRECTED_RETURN = 0.03
RATE_UNCAUGHT_OVER_REPORT = 0.01
RATE_CLEAN_BEFORE_SURVEY = 0.005
RATE_ORPHAN_CLEAN = 0.005
RATE_CYCLE_GAP = 0.01
RATE_MISSING_BARRIER_REASON = 0.05
RATE_MESSY_POSTCODE = 0.10
RATE_BLANK_POSTCODE = 0.01
RATE_INVALID_POSTCODE = 0.005


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------

WORK_TYPES = [
    # code, work_type, category, subcategory, description
    ("CCTV", "CCTV survey", "Survey", "Initial survey", "First camera survey of a sewer length"),
    ("CLN", "Cleaning", "Maintenance", "Jetting", "High-pressure jetting to clear a blockage"),
    ("PCCTV", "Post-clean CCTV", "Survey", "Verification survey", "Camera survey to confirm a length is clear after cleaning"),
]

DEFECT_TYPES = [
    # code, name, category, is_blockage, typical grade range, weight (how common)
    ("RF", "Roots fine", "Service", False, (1, 3), 18),
    ("MR", "Mass Roots", "Service", True, (3, 5), 8),
    ("DES", "Deposits settled", "Service", True, (2, 5), 10),
    ("DEG", "Deposits grease", "Service", True, (2, 4), 7),
    ("IC", "Intruding Connection", "Service", True, (3, 5), 6),
    ("PB", "Proactive Blockage", "Service", True, (3, 5), 5),
    ("TR", "Tap Root", "Service", True, (3, 5), 5),
    ("H", "Hole in pipe", "Structural", False, (3, 5), 5),
    ("CL", "Crack longitudinal", "Structural", False, (2, 4), 12),
    ("CC", "Crack circumferential", "Structural", False, (1, 3), 12),
    ("JDM", "Joint displaced medium", "Structural", False, (2, 3), 10),
    ("B", "Broken pipe", "Structural", False, (4, 5), 3),
    ("D", "Deformed pipe", "Structural", False, (3, 5), 3),
]

# Real public postcode districts with approximate centre points.
# Full postcodes below are generated, so they may or may not exist.
POSTCODE_DISTRICTS = [
    # district, county, lat, lon
    ("M14", "Greater Manchester", 53.444, -2.218),
    ("M20", "Greater Manchester", 53.415, -2.231),
    ("M21", "Greater Manchester", 53.441, -2.277),
    ("BL1", "Greater Manchester", 53.590, -2.450),
    ("BL9", "Greater Manchester", 53.594, -2.290),
    ("OL1", "Greater Manchester", 53.545, -2.110),
    ("SK4", "Greater Manchester", 53.414, -2.183),
    ("WN1", "Greater Manchester", 53.548, -2.630),
    ("WA1", "Cheshire", 53.392, -2.582),
    ("PR1", "Lancashire", 53.759, -2.701),
    ("LA1", "Lancashire", 54.047, -2.801),
    ("L15", "Merseyside", 53.398, -2.917),
    ("CH41", "Merseyside", 53.392, -3.022),
    ("CA1", "Cumbria", 54.893, -2.932),
]

BARRIER_REASONS = [
    # reason, category, weight
    ("No answer", "Customer", 30),
    ("Refused access", "Customer", 10),
    ("Appointment cancelled", "Customer", 8),
    ("Locked gate", "Physical obstruction", 15),
    ("Vehicle parked over manhole", "Physical obstruction", 12),
    ("Manhole cover seized", "Physical obstruction", 8),
    ("Dog on premises", "Safety", 7),
    ("Vulnerable customer", "Safety", 4),
    ("Traffic Management", "Safety", 6),
]

CORRECTION_REASONS = ["Exceeds issued length", "Keying error", "Duplicate metres submitted"]

CONTRACTORS = ["Contractor A", "Contractor B", "Contractor C"]
MATERIALS = ["Vitrified clay", "Concrete", "PVC", "Brick", "Cast iron"]
DIAMETERS_MM = [150, 225, 300, 375, 450, 600]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def next_working_day(d):
    """Move a date forward to Monday if it falls on a weekend."""
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def add_working_days(d, n):
    """Add n working days (Mon-Fri) to a date."""
    d = next_working_day(d)
    for _ in range(n):
        d = next_working_day(d + timedelta(days=1))
    return d


def weighted_choice(rng, items, weight_index):
    """Pick one item from a list of tuples, using the given position as the weight."""
    return rng.choices(items, weights=[item[weight_index] for item in items], k=1)[0]


def messy_postcode(rng, postcode):
    """Return the postcode written the way a person might type it."""
    style = rng.choice(["lower", "nospace", "extra_space"])
    if style == "lower":
        return postcode.lower()
    if style == "nospace":
        return postcode.replace(" ", "")
    return "  " + postcode + " "

def invalid_postcode(rng, postcode):
    """Return a postcode with a mistake that makes it invalid."""
    outward, inward = postcode.split(" ")
    style = rng.choice(["too_short", "outward_only", "swapped"])
    if style == "too_short":
        return postcode[:-1]            # e.g. M20 2A
    if style == "outward_only":
        return outward                  # e.g. M20
    return inward + " " + outward       # e.g. 2AB M20

def messy_contractor_name(rng, name):
    """Return a contractor name typed inconsistently, as in a spreadsheet."""
    return rng.choice([name, name.upper(), name.lower(), name + " ", name.replace(" ", "  ")])


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

def generate(n_lengths, seed):
    rng = random.Random(seed)   # one seeded random source = same output every run
    tables = {}

    # --- Reference tables -------------------------------------------------
    tables["raw_work_types"] = pd.DataFrame(
        [w for w in WORK_TYPES],
        columns=["work_type_code", "work_type", "work_category", "work_subcategory", "description"],
    )
    tables["raw_defect_types"] = pd.DataFrame(
        [(c, n, cat, blk, "High" if hi >= 5 else "Medium" if hi == 4 else "Low", f"{n} ({cat.lower()} defect)")
         for c, n, cat, blk, (_, hi), _ in DEFECT_TYPES],
        columns=["defect_code", "defect_type_name", "defect_category", "is_blockage", "severity", "description"],
    )

    # Postcodes: a handful of generated full postcodes per district
    postcodes = []
    for district, county, lat, lon in POSTCODE_DISTRICTS:
        for _ in range(rng.randint(8, 15)):
            sector = rng.randint(1, 9)
            unit = rng.choice("ABDEFGHJLNPQRSTUWXY") + rng.choice("ABDEFGHJLNPQRSTUWXY")
            postcodes.append({
                "postcode": f"{district} {sector}{unit}",
                "postcode_area": "".join(ch for ch in district if ch.isalpha()),
                "postcode_district": district,
                "postcode_sector": f"{district} {sector}",
                "county": county,
                "region": "North West",
                "latitude": round(lat + rng.uniform(-0.02, 0.02), 5),
                "longitude": round(lon + rng.uniform(-0.03, 0.03), 5),
            })
    postcodes_df = pd.DataFrame(postcodes).drop_duplicates("postcode")
    tables["raw_postcodes"] = postcodes_df

    # --- Contractors and crews --------------------------------------------
    contractors = [
        {"contractor_id": f"C{i + 1:03d}", "contractor_name": name, "is_active": True}
        for i, name in enumerate(CONTRACTORS)
    ]
    tables["raw_contractors"] = pd.DataFrame(contractors)

    crews = []
    for c in contractors:
        letter = c["contractor_name"][-1]
        for crew_type, count in [("CCTV", rng.randint(2, 3)), ("Jetting", rng.randint(1, 2))]:
            for n in range(1, count + 1):
                crews.append({
                    "crew_id": f"{letter}-{crew_type.upper()}-{n:02d}",
                    "contractor_id": c["contractor_id"],
                    "crew_type": crew_type,
                    "crew_size": rng.randint(2, 5),
                    "is_active": True,
                })
    tables["raw_crews"] = pd.DataFrame(crews)
    crew_size = {k["crew_id"]: k["crew_size"] for k in crews}
    cctv_crews = {c["contractor_id"]: [k["crew_id"] for k in crews
                                       if k["contractor_id"] == c["contractor_id"] and k["crew_type"] == "CCTV"]
                  for c in contractors}
    jetting_crews = {c["contractor_id"]: [k["crew_id"] for k in crews
                                          if k["contractor_id"] == c["contractor_id"] and k["crew_type"] == "Jetting"]
                     for c in contractors}

    # --- Projects ---------------------------------------------------------
    # One project (scheme) per drainage area, spread across the districts
    districts_by_county = {}
    for district, county, _, _ in POSTCODE_DISTRICTS:
        districts_by_county.setdefault(county, []).append(district)

    projects = []
    for i, (district, county, _, _) in enumerate(POSTCODE_DISTRICTS[::2]):
        start = PROGRAMME_START + timedelta(weeks=rng.randint(0, 8))
        projects.append({
            "project_id": f"P{1001 + i}",
            "project_name": f"Scheme {i + 1:02d}",
            "programme": "Sewer Improvement Programme",
            "county": county,
            "drainage_area": f"Drainage Area {i + 1:02d}",
            "start_date": start,
            "end_date": PROGRAMME_END,
            "is_active": True,
            "_districts": [d for d in districts_by_county[county]],
        })

    # --- Sewer lengths ----------------------------------------------------
    lengths = []
    for i in range(n_lengths):
        project = rng.choice(projects)
        district = rng.choice(project["_districts"])
        postcode = rng.choice(postcodes_df[postcodes_df["postcode_district"] == district]["postcode"].tolist())
        lengths.append({
            "length_id": f"SL-{i + 1:06d}",
            "project_id": project["project_id"],
            "postcode": postcode,
            "drainage_area": project["drainage_area"],
            "issued_metres": round(rng.uniform(20, 150), 1),
            "diameter_mm": rng.choice(DIAMETERS_MM),
            "material": rng.choice(MATERIALS),
        })
    tables["raw_sewer_lengths"] = pd.DataFrame(lengths)
    tables["raw_projects"] = pd.DataFrame(projects).drop(columns="_districts")

    # --- Batches (CCTV) ---------------------------------------------------
    # Lengths in each project are grouped into batches of 25-60 and issued to one contractor
    batches = []
    batch_lengths = {}
    batch_no = 0
    for project in projects:
        project_lengths = [l for l in lengths if l["project_id"] == project["project_id"]]
        rng.shuffle(project_lengths)
        n_batches = max(1, round(len(project_lengths) / 42))
        last_issue = PROGRAMME_END - timedelta(weeks=8)
        spacing_days = (last_issue - project["start_date"]).days / n_batches
        issue_date = project["start_date"]
        while project_lengths:
            size = rng.randint(25, 60)
            group, project_lengths = project_lengths[:size], project_lengths[size:]
            batch_no += 1
            contractor = rng.choice(contractors)
            batch_id = f"B{batch_no:04d}"
            batches.append({
                "batch_id": batch_id,
                "batch_number": batch_no,
                "batch_name": f"{project['project_name']} - Batch {batch_no}",
                "project_id": project["project_id"],
                "contractor_id": contractor["contractor_id"],
                "work_type_category": "CCTV",
                "batch_start_date": next_working_day(issue_date),
                "batch_end_date": None,   # filled in once the work is simulated
                "is_active": True,
            })
            batch_lengths[batch_id] = group
            issue_date += timedelta(days=round(spacing_days * rng.uniform(0.7, 1.3)))

    batches.sort(key=lambda b: (b["batch_start_date"], b["batch_id"]))   # simulate in date order

    # --- Simulate the work ------------------------------------------------
    returns = []     # raw_daily_returns
    defects = []     # raw_defects
    crew_next_free = {}   # the next date each CCTV crew is available
    return_seq = 0
    defect_seq = 0

    def new_return(**row):
        nonlocal return_seq
        return_seq += 1
        row["return_id"] = f"R{return_seq:07d}"
        returns.append(row)
        return row

    def new_defect(survey_return, defect_type):
        nonlocal defect_seq
        defect_seq += 1
        code, _, _, is_blockage, (g_lo, g_hi), _ = defect_type
        length = survey_return["_length"]
        row = {
            "defect_id": f"D{defect_seq:07d}",
            "return_id": survey_return["return_id"],
            "length_id": length["length_id"],
            "defect_code": code,
            "position_m": round(rng.uniform(0, length["issued_metres"]), 1),
            "grade": rng.randint(g_lo, g_hi),
            "_is_blockage": is_blockage,
            "_date": survey_return["return_date"],
        }
        defects.append(row)
        return row

    blockages = []   # (defect row, length, contractor_id) waiting to be cleaned

    for batch in batches:
        contractor_id = batch["contractor_id"]
        last_date = batch["batch_start_date"]
        for length in batch_lengths[batch["batch_id"]]:
            # The crew that is free soonest takes the next length
            crew = min(cctv_crews[contractor_id],
                       key=lambda c: crew_next_free.get(c, (batch["batch_start_date"], 0))[0])
            day, used = crew_next_free.get(crew, (batch["batch_start_date"], 0))
            if day < batch["batch_start_date"]:
                day, used = batch["batch_start_date"], 0
            day = next_working_day(day)
            capacity = METRES_PER_PERSON_DAY * crew_size[crew] * rng.uniform(*DAILY_VARIATION)

            remaining = length["issued_metres"]
            survey_rows = []
            while remaining > 0:
                available = capacity - used
                if available <= 5:   # day is full, move to the next working day
                    day, used = add_working_days(day, 1), 0
                    capacity = METRES_PER_PERSON_DAY * crew_size[crew] * rng.uniform(*DAILY_VARIATION)
                    continue
                done = round(min(remaining, available), 1)
                remaining = round(remaining - done, 1)
                used += done
                survey_rows.append(new_return(
                    return_date=day, crew_id=crew, length_id=length["length_id"],
                    batch_id=batch["batch_id"], work_type_code="CCTV",
                    reported_metres=done, corrected_metres=None, correction_reason=None,
                    is_length_complete=(remaining <= 0),
                    triggering_defect_id=None, clean_cycle=None, _length=length,
                ))
            crew_next_free[crew] = (day, used)
            last_date = max(last_date, day)

            # Defects are recorded when the survey of the length is finished
            final_survey = survey_rows[-1]
            n_defects = rng.choices([0, 1, 2, 3, 4], weights=[45, 30, 15, 7, 3])[0]
            length_blockage = None
            for _ in range(n_defects):
                d = new_defect(final_survey, weighted_choice(rng, DEFECT_TYPES, 5))
                if d["_is_blockage"] and length_blockage is None:
                    length_blockage = d
            if length_blockage:
                blockages.append((length_blockage, length, contractor_id, batch["batch_id"]))

        batch["batch_end_date"] = last_date

    tables["raw_batches"] = pd.DataFrame(batches)

    # --- Clean / re-survey loop for each blockage -------------------------
    for blockage, length, contractor_id, batch_id in blockages:
        trigger = blockage
        clean_date = add_working_days(blockage["_date"], rng.randint(3, 20))
        for cycle in range(1, MAX_CLEAN_CYCLES + 1):
            if clean_date > PROGRAMME_END:
                break   # not cleaned yet = still an open blockage
            new_return(
                return_date=clean_date, crew_id=rng.choice(jetting_crews[contractor_id]),
                length_id=length["length_id"], batch_id=batch_id, work_type_code="CLN",
                reported_metres=length["issued_metres"], corrected_metres=None, correction_reason=None,
                is_length_complete=True, triggering_defect_id=trigger["defect_id"],
                clean_cycle=cycle, _length=length,
            )
            check_date = add_working_days(clean_date, rng.randint(1, 5))
            if check_date > PROGRAMME_END:
                break
            check = new_return(
                return_date=check_date, crew_id=rng.choice(cctv_crews[contractor_id]),
                length_id=length["length_id"], batch_id=batch_id, work_type_code="PCCTV",
                reported_metres=length["issued_metres"], corrected_metres=None, correction_reason=None,
                is_length_complete=True, triggering_defect_id=None, clean_cycle=None, _length=length,
            )
            if rng.random() < BLOCKAGE_CLEARED_FIRST_TIME:
                break   # clear
            # Still blocked: record the blockage again on the re-survey and clean again
            same_type = next(t for t in DEFECT_TYPES if t[0] == blockage["defect_code"])
            trigger = new_defect(check, same_type)
            clean_date = add_working_days(check_date, rng.randint(2, 10))

    # Drop anything simulated beyond the end of the programme
    returns = [r for r in returns if r["return_date"] <= PROGRAMME_END]
    kept_ids = {r["return_id"] for r in returns}
    defects = [d for d in defects if d["return_id"] in kept_ids]

    # --- Visit attempts (separate customer access system) -----------------
    # Before surveying some lengths, crews need access via a property.
    # This system only knows the postcode, not the sewer length.
    first_survey = {}
    for r in returns:
        if r["work_type_code"] == "CCTV":
            first_survey.setdefault(r["length_id"], r["return_date"])
    reason_lookup = {r[0]: r[1] for r in BARRIER_REASONS}
    attempts = []
    attempt_seq = 0
    for length in lengths:
        if length["length_id"] not in first_survey or rng.random() > SHARE_OF_LENGTHS_NEEDING_ACCESS:
            continue
        n_attempts = rng.choices([1, 2, 3, 4], weights=[55, 25, 12, 8])[0]
        attempt_day = next_working_day(
            first_survey[length["length_id"]] - timedelta(days=rng.randint(4, 7) * n_attempts))
        property_ref = f"PR-{rng.randint(100000, 999999)}"
        for n in range(1, n_attempts + 1):
            attempt_seq += 1
            succeeded = (n == n_attempts) and rng.random() < 0.9   # last attempt usually works
            reason = None if succeeded else weighted_choice(rng, BARRIER_REASONS, 2)[0]
            if reason and rng.random() < RATE_MISSING_BARRIER_REASON:
                reason = None   # injected: failed visit with no reason recorded
            postcode = length["postcode"]
            if rng.random() < RATE_MESSY_POSTCODE:
                postcode = messy_postcode(rng, postcode)   # injected: hand-typed postcode
            attempts.append({
                "attempt_id": f"VA{attempt_seq:07d}",
                "property_ref": property_ref,
                "postcode": postcode,
                "attempt_datetime": datetime.combine(attempt_day, datetime.min.time())
                                    + timedelta(hours=rng.randint(8, 17), minutes=rng.choice([0, 15, 30, 45])),
                "outcome": "Success" if succeeded else "Failed",
                "barrier_reason": reason,
            })
            attempt_day = add_working_days(attempt_day, rng.randint(2, 6))
    tables["raw_visit_attempts"] = pd.DataFrame(attempts)
    tables["raw_barrier_reasons"] = pd.DataFrame(
        [(r, c) for r, c, _ in BARRIER_REASONS], columns=["barrier_reason", "barrier_category"])

    # --- Weekly targets (planning spreadsheet) ----------------------------
    returns_df = pd.DataFrame(returns)
    returns_df["week_start"] = returns_df["return_date"].apply(lambda d: d - timedelta(days=d.weekday()))
    returns_df = returns_df.merge(tables["raw_crews"][["crew_id", "contractor_id"]], on="crew_id")
    actual = (returns_df.groupby(["contractor_id", "work_type_code", "week_start"])["reported_metres"]
              .sum().reset_index())
    name_by_id = {c["contractor_id"]: c["contractor_name"] for c in contractors}
    targets = []
    for _, row in actual.iterrows():
        if row["work_type_code"] == "PCCTV":
            continue   # targets are only set for CCTV and cleaning
        targets.append({
            "contractor": messy_contractor_name(rng, name_by_id[row["contractor_id"]]),  # injected
            "work_type": "CCTV" if row["work_type_code"] == "CCTV" else "Cleaning",
            "week_commencing": row["week_start"].strftime("%d/%m/%Y"),   # UK text date, as typed
            "target_metres": int(round(row["reported_metres"] * rng.uniform(0.9, 1.2), -1)),
        })
    tables["raw_weekly_targets"] = pd.DataFrame(targets)

    # --- Inject data problems into daily returns --------------------------
    clean_rows = [r for r in returns if r["work_type_code"] == "CLN"]
    for r in returns:
        roll = rng.random()
        if roll < RATE_CORRECTED_RETURN:
            # Over-reported, then corrected by the checker
            r["corrected_metres"] = r["reported_metres"]
            r["reported_metres"] = round(r["reported_metres"] * rng.uniform(1.3, 2.5), 1)
            r["correction_reason"] = rng.choice(CORRECTION_REASONS)
        elif roll < RATE_CORRECTED_RETURN + RATE_UNCAUGHT_OVER_REPORT:
            # Over-reported and nobody noticed
            r["reported_metres"] = round(r["reported_metres"] * rng.uniform(1.5, 3.0), 1)

    for r in rng.sample(clean_rows, max(1, int(len(clean_rows) * RATE_CLEAN_BEFORE_SURVEY))):
        r["return_date"] = r["return_date"] - timedelta(days=rng.randint(30, 60))   # clean before its survey
    for r in rng.sample(clean_rows, max(1, int(len(clean_rows) * RATE_ORPHAN_CLEAN))):
        r["triggering_defect_id"] = f"D{rng.randint(8000000, 9999999)}"   # defect that doesn't exist
    for r in rng.sample(clean_rows, max(1, int(len(clean_rows) * RATE_CYCLE_GAP))):
        r["clean_cycle"] = r["clean_cycle"] + 1   # cycle numbers 1, 3 with no 2

    duplicates = []
    for r in rng.sample(returns, int(len(returns) * RATE_DUPLICATE_RETURN)):
        return_seq += 1
        dup = dict(r)
        dup["return_id"] = f"R{return_seq:07d}"   # same work submitted twice, new ID
        duplicates.append(dup)
    returns.extend(duplicates)

    tables["raw_daily_returns"] = (
        pd.DataFrame(returns)
        .drop(columns=["_length"])
        .sort_values(["return_date", "crew_id", "return_id"])
        .astype({"clean_cycle": "Int64"})
    )
    tables["raw_defects"] = pd.DataFrame(defects).drop(columns=["_is_blockage", "_date"])

    # Sewer lengths: some postcodes blank or invalid
    lengths_df = tables["raw_sewer_lengths"]
    for i in lengths_df.index:
        roll = rng.random()
        if roll < RATE_BLANK_POSTCODE:
            lengths_df.at[i, "postcode"] = None
        elif roll < RATE_BLANK_POSTCODE + RATE_INVALID_POSTCODE:
            lengths_df.at[i, "postcode"] = invalid_postcode(rng, lengths_df.at[i, "postcode"])

    return tables


def main():
    parser = argparse.ArgumentParser(description="Generate synthetic sewer programme data.")
    parser.add_argument("--lengths", type=int, default=4000, help="number of sewer lengths (default 4000)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    parser.add_argument("--out", default="data", help="output folder (default data)")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tables = generate(args.lengths, args.seed)

    print(f"Writing {len(tables)} tables to {out.resolve()}")
    for name, df in sorted(tables.items()):
        df.to_csv(out / f"{name}.csv", index=False)
        print(f"  {name:<22} {len(df):>7,} rows")


if __name__ == "__main__":
    main()
