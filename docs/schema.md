# Data model

This project models a fictional utility sewer-improvement programme. Contractors CCTV-survey sewer lengths, record defects, and clean lengths where blockages are found. All data is synthetic.

The model has two layers:

- **Source (raw) layer**: what arrives from three separate source systems, messy and inconsistent on purpose.
- **Mart layer**: a star schema built in dbt, which Power BI reads.

```mermaid
flowchart LR
    A[Contractor returns system] --> S[dbt staging]
    B[Customer access system] --> S
    C[Planning spreadsheet] --> S
    D[Reference data] --> S
    S --> I[dbt intermediate]
    I --> M[Marts: star schema]
    M --> P[Power BI]
```

---

## Business process

1. A **project** (a scheme) is split into **batches**. Each batch is a group of sewer lengths issued to one contractor for one work type.
2. A crew **CCTV-surveys** each length and records any **defects** (e.g. mass roots, fine roots, cracks). One length can have several defects.
3. If a **blockage** is found, the length is **cleaned**.
4. After cleaning, the length is **CCTV'd again**. If it's still blocked, it's cleaned again, until it's clear.
5. Separately, the customer access system logs **visit attempts** at properties, including failed access and the barrier reason.
6. Contractors are measured against **weekly targets** kept in a planning spreadsheet.

---

## Source (raw) layer

| Source system | Table | Grain | Notes |
|---|---|---|---|
| Contractor returns | `raw_contractors` | One per contractor | |
| Contractor returns | `raw_crews` | One per crew | Belongs to a contractor |
| Contractor returns | `raw_projects` | One per project | |
| Contractor returns | `raw_batches` | One per batch | Issued to one contractor, one work type |
| Contractor returns | `raw_sewer_lengths` | One per sewer length | Issued metres (what the contractor is asked to survey), diameter, material, postcode |
| Contractor returns | `raw_daily_returns` | One per crew × length × work type × day | Reported metres, corrected metres, correction reason |
| Contractor returns | `raw_defects` | One per defect observed | Linked to a CCTV return; position along the length in metres |
| Customer access | `raw_visit_attempts` | One per visit attempt | **Separate system:** links to the rest only by postcode |
| Planning spreadsheet | `raw_weekly_targets` | One per contractor × work type × week | **Contractor held as free text**, cleaned in staging |
| Reference | `raw_work_types`, `raw_defect_types`, `raw_postcodes` | One per code | |

### Integration challenges (deliberate)

- **Visit attempts** come from a different system and share only **postcode** with the warehouse data. They're reported at postcode level, because one postcode can hold several sewer lengths, so an attempt can't be tied to a specific length.
- **Weekly targets** come from a spreadsheet with contractor names typed by hand (inconsistent casing and spacing). Staging matches them to `dim_contractor`.
- **Daily returns** include corrections. The originally reported metres are kept alongside the final metres, with a reason, as an audit trail.

---

## Mart layer (star schema)

### Activity and defects

```mermaid
erDiagram
    fct_activity {
        int activity_key PK
        int date_key FK
        int project_key FK
        int batch_key FK
        int contractor_key FK
        int crew_key FK
        int sewer_length_key FK
        int postcode_key FK
        int work_type_key FK
        decimal metres_reported
        decimal metres_final
        boolean is_corrected
        string correction_reason
        boolean is_length_complete
    }
    fct_defects {
        int defect_key PK
        int date_key FK
        int project_key FK
        int batch_key FK
        int contractor_key FK
        int sewer_length_key FK
        int postcode_key FK
        int defect_type_key FK
        decimal position_m
        int grade
    }
    fct_blockage_lifecycle {
        int defect_key PK
        int sewer_length_key FK
        int contractor_key FK
        int found_date_key FK
        int cleared_date_key FK
        int clean_cycles
        int days_to_clear
        boolean is_open
    }
    dim_date ||--o{ fct_activity : "day"
    dim_project ||--o{ fct_activity : "project"
    dim_batch ||--o{ fct_activity : "batch"
    dim_contractor ||--o{ fct_activity : "contractor"
    dim_crew ||--o{ fct_activity : "crew"
    dim_sewer_length ||--o{ fct_activity : "length"
    dim_postcode ||--o{ fct_activity : "postcode"
    dim_work_type ||--o{ fct_activity : "work type"
    dim_defect_type ||--o{ fct_defects : "defect type"
    dim_sewer_length ||--o{ fct_defects : "length"
    dim_date ||--o{ fct_defects : "day"
    dim_contractor ||--o{ fct_defects : "contractor"
    fct_defects ||--o| fct_blockage_lifecycle : "blockage"
    dim_sewer_length ||--o{ fct_blockage_lifecycle : "length"
```

### Access and targets

```mermaid
erDiagram
    fct_visit_attempts {
        int visit_attempt_key PK
        int date_key FK
        int postcode_key FK
        int barrier_reason_key FK
        string outcome
        boolean is_successful
    }
    fct_weekly_targets {
        int weekly_target_key PK
        int week_start_date_key FK
        int contractor_key FK
        int work_type_key FK
        decimal target_metres
    }
    dim_date ||--o{ fct_visit_attempts : "day"
    dim_postcode ||--o{ fct_visit_attempts : "postcode"
    dim_barrier_reason ||--o{ fct_visit_attempts : "reason"
    dim_date ||--o{ fct_weekly_targets : "week"
    dim_contractor ||--o{ fct_weekly_targets : "contractor"
    dim_work_type ||--o{ fct_weekly_targets : "work type"
```

### Fact tables

| Table | Grain | Purpose |
|---|---|---|
| `fct_activity` | One row per crew × sewer length × work type × day | Metres CCTV'd / cleaned; days a length or batch took (first to last activity date) |
| `fct_defects` | One row per defect observed | Defect counts and rates by type, severity, contractor, area |
| `fct_blockage_lifecycle` | One row per blockage (accumulating snapshot) | Clean cycles, days to clear, cleared first time, open blockages |
| `fct_visit_attempts` | One row per visit attempt | Access success rate and barrier reasons by postcode |
| `fct_weekly_targets` | One row per contractor × work type × week | Planned vs actual metres |

### Dimension tables

| Table | Key columns |
|---|---|
| `dim_date` | date_key, full_date, day_name, week_number, week_start_date, month_name, quarter, year, year_month, year_quarter, is_weekend, financial_year |
| `dim_postcode` | postcode_key, postcode, postcode_area, postcode_district, postcode_sector, county, region, latitude, longitude |
| `dim_project` | project_key, project_no, project_name, county, drainage_area, programme, start_date, end_date, is_active |
| `dim_batch` | batch_key, batch, batch_number, work_type_category, batch_start_date, batch_end_date, is_active |
| `dim_contractor` | contractor_key, contractor_name, is_active |
| `dim_crew` | crew_key, crew_ref, contractor_name, crew_type, is_active |
| `dim_sewer_length` | sewer_length_key, length_ref, issued_metres, diameter_mm, material, drainage_area, postcode |
| `dim_work_type` | work_type_key, work_type, work_category, work_subcategory, description, is_active |
| `dim_defect_type` | defect_type_key, defect_type_name, defect_category, severity, description, is_active |
| `dim_barrier_reason` | barrier_reason_key, barrier_reason, barrier_category |

Work types include **CCTV survey**, **Cleaning**, and **Post-clean CCTV**.

---

## Report → model map

| Report | Facts | Key measures |
|---|---|---|
| Contractor Productivity | `fct_activity`, `fct_weekly_targets`, `fct_blockage_lifecycle` | Metres per crew per day, plan vs actual, cleared first time %, rework metres |
| Missed Opportunities | `fct_visit_attempts` | Access success rate, failed attempts by barrier reason and postcode |
| SLA | *Parked*: SLA definitions to be added to `dim_work_type` later | |

---

## Open decisions

- **SLA definitions** are parked for now.
- **Postcodes:** the generator uses a small set of real, public postcode districts. A later option is loading free ONS postcode reference data.