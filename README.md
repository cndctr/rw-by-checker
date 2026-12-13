# rw-by-checker

CLI tool to check available train seats on [rw.by](https://pass.rw.by).
Queries the live timetable, filters by train type / selling status /
price, and groups results by time of day. Wheelchair (♿) places that
rw.by merges into regular entries are split out and reported separately.

## Install

### Standalone executable — no Python required (Windows)

Download `rw-by-checker.exe` from the GitHub Release and run it
directly. City codes and presets are embedded in the binary. Windows
may show a SmartScreen prompt because the binary is unsigned.

### From source

Requires Python ≥ 3.11:

```powershell
uv sync
uv run rw-by-checker --list-presets
```

or with pip:

```powershell
pip install .
rw-by-checker --list-presets
```

## Usage

```powershell
# By preset (see below)
.\rw-by-checker.exe --preset way_home_normal --date <YYYY-MM-DD>

# Directly
.\rw-by-checker.exe --from-city minsk --to-city orsha --date <YYYY-MM-DD>

# With filters
.\rw-by-checker.exe --from-city minsk --to-city orsha --date <YYYY-MM-DD> `
    --train-types international,regional_business `
    --selling true --price-range normal
```

| Option | Values | Description |
|---|---|---|
| `--from-city`, `--to-city` | city alias (see below) | Route |
| `--date` | `YYYY-MM-DD` | Travel date |
| `--preset` | preset name | Route + filters from `presets.json` |
| `--list-presets` | — | List presets and exit |
| `--train-types` | comma-separated | `international`, `regional_business`, `interregional_economy`, `interregional_business`, `regional_economy` |
| `--selling` | `true` \| `false` | Only trains where ticket selling is allowed/disallowed |
| `--price-range` | `cheap` \| `normal` \| `expensive` | Min ticket price `< 10`, `10–20`, `> 20` BYN |
| `--list-types` | — | List train types present in the response and exit |

Explicit flags override preset values.

### Presets

| Preset | Route | Filters |
|---|---|---|
| `way_home_normal` | `minsk` → `orsha` | selling, international/regional_business, normal price |
| `way_back_normal` | `orsha` → `minsk` | selling, international/regional_business, normal price |

### Supported cities

Currently only `minsk` (Минск-Пассажирский) and `orsha`
(Орша-Центральная). Add a city by appending a row
(`City,City_alias,exp_code,esr_code`) to
[`rw_by_checker/data/cities.csv`](rw_by_checker/data/cities.csv).

## Build the executable yourself

PyInstaller does not cross-compile, so build on the OS you want to ship:

```powershell
uv sync --group dev
uv run --group dev python build_exe.py
# -> dist\rw-by-checker.exe   (Linux/macOS: dist/rw-by-checker)
```

## Development

```powershell
uv sync --group dev
uv run python -m rw_by_checker --list-presets
uv build   # -> dist/*.whl + dist/*.tar.gz
```
