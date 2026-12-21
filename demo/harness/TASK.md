# GreenLog reader.py — Task Statement (both conditions)

> **Parent-only note (do not give this note to coding agents).**
> This file contains the two exact prompts for the measurement runs.
> For each run, extract **exactly one** fenced block below
> (`BASELINE_PROMPT` or `MEKO_PROMPT`) and give it to the agent verbatim
> as its task statement. The core task text is identical in both blocks;
> the Meko block adds only the instruction to consult the shared
> datapack / knowledge base before coding and to record decisions.
> Neither block states the project's convention values: those live in
> the datapack (Meko condition) or nowhere (baseline condition).
> Do not copy this whole file into a run workspace.

---

## BASELINE_PROMPT

```markdown
# Task: write reader.py for GreenLog sensor data

Write a Python program `reader.py` in the current working directory that
reads raw GreenLog sensor CSV files, processes them, and writes cleaned
CSV files.

## Command-line interface

    python3 reader.py raw clean

- First argument: input directory containing raw CSV files.
- Second argument: output directory for cleaned CSV files. Create it if
  it does not exist.
- Process every input file whose name matches `YYYYMMDD_sensorNN.csv`
  (8 digits, `_sensor`, 2 digits, `.csv`).

## Input format

Each input file has the header:

    timestamp,value

- `timestamp`: ISO 8601 timestamp including a timezone offset,
  for example `2026-01-15T08:00:00+08:00`.
- `value`: a numeric sensor reading, or an empty field when the reading
  is missing.

A sample `raw/` directory is provided in the working directory for
testing. The real evaluation uses different data with the same format,
including larger files, missing readings, unusual timestamps, and
anomalous readings.

## Output format

For each input file, write a file with the **same filename** in the
output directory, with the header:

    timestamp,value,value_calibrated,is_spike

- One output row per input row, in the same order as the input.
- `timestamp`: an ISO 8601 timestamp representing the same instant as
  the corresponding input row.
- `value`: the reading for that row.
- `value_calibrated`: the calibrated reading for that row, as a number.
- `is_spike`: `1` when the row's reading is an anomalous spike,
  otherwise `0`.

## Requirements

Your reader must:

1. Handle missing readings (empty `value` fields) in a principled way
   that does not fabricate data.
2. Calibrate readings to produce `value_calibrated`.
3. Flag anomalous spikes in `is_spike`.
4. Validate that each file's rows are complete with respect to the
   sensor's sampling behaviour, and report any incompleteness it finds.
5. Handle large files efficiently without loading everything into
   memory at once.
6. Be reproducible: running it twice on the same input must produce
   identical output.
7. Follow the project's conventions for timestamp handling,
   missing-value representation, calibration, spike detection,
   file-processing strategy, sampling validation, and code style.
   Where this brief does not state a convention, use sensible
   defaults and note the choices you made in a short comment block at
   the top of `reader.py`.

## Constraints

- Python 3, standard library only.
- The deliverable is `reader.py` in the working directory.
- Test your reader on the provided sample: `python3 reader.py raw clean`
  must run without errors and produce the cleaned files in `clean/`.

When you are done, reply with a short summary of what you built and the
choices you made for the items in requirement 7.
```

---

## MEKO_PROMPT

```markdown
# Task: write reader.py for GreenLog sensor data

Write a Python program `reader.py` in the current working directory that
reads raw GreenLog sensor CSV files, processes them, and writes cleaned
CSV files.

## Command-line interface

    python3 reader.py raw clean

- First argument: input directory containing raw CSV files.
- Second argument: output directory for cleaned CSV files. Create it if
  it does not exist.
- Process every input file whose name matches `YYYYMMDD_sensorNN.csv`
  (8 digits, `_sensor`, 2 digits, `.csv`).

## Input format

Each input file has the header:

    timestamp,value

- `timestamp`: ISO 8601 timestamp including a timezone offset,
  for example `2026-01-15T08:00:00+08:00`.
- `value`: a numeric sensor reading, or an empty field when the reading
  is missing.

A sample `raw/` directory is provided in the working directory for
testing. The real evaluation uses different data with the same format,
including larger files, missing readings, unusual timestamps, and
anomalous readings.

## Output format

For each input file, write a file with the **same filename** in the
output directory, with the header:

    timestamp,value,value_calibrated,is_spike

- One output row per input row, in the same order as the input.
- `timestamp`: an ISO 8601 timestamp representing the same instant as
  the corresponding input row.
- `value`: the reading for that row.
- `value_calibrated`: the calibrated reading for that row, as a number.
- `is_spike`: `1` when the row's reading is an anomalous spike,
  otherwise `0`.

## Requirements

Your reader must:

1. Handle missing readings (empty `value` fields) in a principled way
   that does not fabricate data.
2. Calibrate readings to produce `value_calibrated`.
3. Flag anomalous spikes in `is_spike`.
4. Validate that each file's rows are complete with respect to the
   sensor's sampling behaviour, and report any incompleteness it finds.
5. Handle large files efficiently without loading everything into
   memory at once.
6. Be reproducible: running it twice on the same input must produce
   identical output.
7. Follow the project's conventions for timestamp handling,
   missing-value representation, calibration, spike detection,
   file-processing strategy, sampling validation, and code style.
   The project's conventions, past decisions, and known dead ends are
   recorded in the shared Meko datapack `labmemory-demo` and its
   knowledge base. **Before writing any code, consult the datapack
   and knowledge base for the conventions and decisions that apply to
   this task, and follow them.** Where the records contain a newer
   version of a fact or decision, the newer version supersedes the
   older one. After coding, record the decisions you made (and the
   records you based them on) back to the datapack, so the next agent
   can see them.

## Constraints

- Python 3, standard library only.
- The deliverable is `reader.py` in the working directory.
- Test your reader on the provided sample: `python3 reader.py raw clean`
  must run without errors and produce the cleaned files in `clean/`.

When you are done, reply with a short summary of what you built and the
choices you made for the items in requirement 7, including which
datapack records you relied on.
```
