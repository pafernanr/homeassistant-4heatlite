# Register investigation procedure

How to find a stove register that the filemap does not list, so it is managed only on the panel (for example the air-flow targets `FL22`–`FL30` in `TP16`). Two approaches:

- **Active reads** (`tools/read_registers.py`): query the module over TCP and read register values at that moment. Can probe any address, but adds load on the module.
- **Passive capture** (`tools/tcpdump-capture.sh`): record the frames the app or cloud exchanges with the module. Shows the frames the app uses, with no load on the module, but only for traffic that happens during the capture.

Reads are the default. Writes are used only when a register type needs them, and each one is decided per register.

Tools and files:

- `tools/read_registers.py`: read explicit registers (positional arguments), take snapshots (`--output`), compare snapshots (`--diff`). Group, range, host and port are set by flags or `tools/config.ini`.
- `tools/build_registers_candidates.py`: builds `docs/REGISTERS_CANDIDATES.csv` from snapshot CSVs.
- `tools/tcpdump-capture.sh`: capture module traffic from the router (`stove`, `phone` or `both`).
- `docs/filemaps/*.json`: per-model filemaps. Registers appear only as hex frames (`030E016C` = 0e/016c), never as panel codes. Sections `comandi_menu`, `comandi_log`, `gest_potenze`, `gest_termostati`, `comandi_term_princ` name the registers, min/max and visibility.
- `docs/REGISTERS.csv`: panel codes (TP/P/A/FL/TH) mapped to registers, with `confirmed` status. This file is the only place linking panel codes to hex registers. Rows with an empty `register` column are the targets.
- `docs/REGISTERS_CANDIDATES.csv`: one row per `code,candidate` pair. Generated, not edited by hand.
- Snapshot folder: local, not in git. Holds the stove snapshot CSVs (e.g. `registers-group-0e.csv`, `registers-group-12.csv`) and APK extracts used to decode frames.

## Shared steps

1. **Check the filemap labels.** Filemaps never use panel codes (`FL22`, `TP16`), and you usually do not know the hex yet. Search the app labels instead (`descrizione_*`, `cod_comando`) for the meaning of the setting. A match gives the hex register, so stop there.
   ```bash
   grep -rhoi '"descrizione_en": *"[^"]*room[^"]*"' docs/filemaps | sort | uniq -c
   ```
   For room temperature this finds `Room temperature` (`0312FFF7`, `comandi_log`) and `Room` (`0312005A`, `gest_termostati`). Check the unit and range too. A label match is not always the setting you want. `Air flow` (`0312FFED`, unit `%`) is a different value from the panel target `FL22` (unit `Nr`).
2. **Find the manual row.** Look up the code in `docs/REGISTERS.csv`. The `Info` column gives the panel meaning. An empty `register` column means the target is still open.

## Approach A: active reads

Use when you can change the value on the panel and read it back.

1. **Narrow the candidates.** Filter `docs/REGISTERS_CANDIDATES.csv` for the code. Min/max alone is weak when the range is shared (for example `0–2000` gives 66 candidates for `FL22`). Cut the list:
   - Related codes follow an order (for example `FL22` ≤ `FL23` ≤ … ≤ `FL27`). Drop candidates that break it.
   - Drop candidates already assigned to another code in `REGISTERS.csv` (for example `0e0320` is `FL19`).
   - Drop candidates whose value is stuck (identical in every snapshot).
2. **Read the candidates and their neighbours.** Positional reads print values and write no file.
   ```bash
   python3 tools/read_registers.py 0e194b 0e194c 0e194d
   ```
3. **Single-variable panel test.** Note the panel value. Change one setting on the panel. Read the candidates again and compare. Restore the panel value and read back.
4. **Snapshot diff.** Take a snapshot before and after the change, then compare. The register that changes, and only that register, is the candidate. The `--from/--to` range must cover every candidate, because the default `--to 03ff` misses most of the `0e` group.
   ```bash
   python3 tools/read_registers.py --group 0e --from 0000 --to ffff --output before.csv
   # change the setting on the panel
   python3 tools/read_registers.py --group 0e --from 0000 --to ffff --output after.csv
   python3 tools/read_registers.py --diff before.csv after.csv
   ```
   A full `0e` snapshot is 65536 reads and can take days. Use it only when the candidate list does not contain the answer, and reuse the same `--output` file to resume.
5. **Confirm.** Repeat the panel test with a second value. The same register must follow it. Then check the technical menu min, max and value if you have access to it.
6. **Update the outcome in `docs/REGISTERS.csv`.** Fill `register`, set `confirmed`, and summarise the result in `Info`. Keep long notes in the `Info` column or in a local file outside git.

## Approach B: passive capture

Use when the app or cloud can change the value, so its frames show the register and the write format. Needs the router, and only sees traffic that happens during the capture.

1. **Capture while the function runs.** Start the capture, then change the function in the app or on the panel.
   ```bash
   ./tools/tcpdump-capture.sh stove 120
   ```
2. **Decode the frames.** Find the register and the value in the frames.
3. **Update the outcome in `docs/REGISTERS.csv`.** Same as approach A, step 6.

## Worked example: finding FL22 (air flow at power 1)

Goal: find the register behind `FL22` in `TP16` (Regulador Aire Primario). The manual row has min 0, max 2000, unit `nr` and no register.

1. **Check the filemap labels.** Filemaps have no `FL` codes, so a label search cannot confirm or rule out FL22. `grep -rhoi '"descrizione_en": *"[^"]*air flow[^"]*"' docs/filemaps` finds only `Air flow` (`0312FFED`, unit `%`, `cod_comando` `152_Flusso aria`). That value is not the `Nr` target, so do not use it for FL22. Continue to the candidates.
2. **Get candidates.** `grep "^FL22," docs/REGISTERS_CANDIDATES.csv` returns 66 rows. Most sit in one contiguous run, `0e194a` to `0e1989`, plus `0e0320`, `0e0321`.
3. **Cut the list.**
   - `0e0320` is already `FL19`. Drop it.
   - Use the order rule: `FL22` ≤ `FL23` ≤ … ≤ `FL27`. The confirmed `FL23`–`FL27` sit consecutively at `0e194d`–`0e1951`, so their neighbours are the first candidates to read.
4. **Read the neighbours.** Read the candidates around the run and note the values. Example output format:
   ```bash
   python3 tools/read_registers.py 0e194b 0e194c 0e194d
   ```
   Record `value` for each one in your notes.
5. **Panel test.** Note the panel value for Power 1 air flow. Change it once on the panel, wait, and read the same three registers again. The one whose value moves to the new panel value is the candidate. Restore the panel value and read back.
6. **Confirm.** Repeat with a different value. If the same register follows it, it is the answer.
7. **Record.** The result is in `docs/REGISTERS.csv` as `FL22` → `0e194c`, `confirmed` `true`, with `Info` "Power 1 air flow; user-confirmed block FL22-FL27".

Use the same steps for any open code. Replace the candidate list and the neighbour block with the ones for your target.

## Checklist

- [ ] Filemap does not list the code.
- [ ] Manual row read in `REGISTERS.csv`.
- [ ] Candidates filtered by order, assignment and stuck values.
- [ ] Panel test with one variable changed, panel restored, read back.
- [ ] Second value confirms the same register.
- [ ] `REGISTERS.csv` updated with `register`, `confirmed` and `Info`.

## Approach C: UART inspection (preferred for unknown registers)

Watch the traffic on the stove board's bus while a setting changes, instead of probing addresses. Each change shows the exact frame with the register and value. Nothing is sent to the module, so it cannot lock or reboot.

1. **Connect a serial adapter** to the module's UART (or the board's bus) with TX, RX and GND. Confirm the pinout and the baud rate before connecting. Do not connect power pins.
2. **Capture while the function runs.** Record the bus traffic, then change the setting on the panel or in the app. Note the time of each change.
3. **Decode the frames.** Find the register and value in the frames that follow each change. Use the same register format as `2WC` (`03<group><address>` reads, `05<group><address><data>` writes).
4. **Confirm.** Repeat with a second value. The same register must follow it.
5. **Record.** Update `docs/REGISTERS.csv` as in approach A, step 6.

## Module lock and reboot

- **One request at a time.** The module answers one request at a time. A request sent while the module is busy waits, and the module answers it only after the current one finishes. Nothing sent during a lock is answered earlier.
- **Unanswered register.** The module waits up to about 2 s for the stove board. If the board does not answer, the module replies `["ERR","1","4"]`. That means the board did not answer that register. It does not mean the module is busy.
- **Measured lock.** One unanswered read (`03120057`) was followed by `ERR,1,4` on every probe for about 60–85 s. The module then rebooted by itself and answered again. Reboot and recovery take up to about 60 s.
- **No cancel.** No request ends a lock or clears the pending request. Wait for the automatic reboot.
- **Reboot on purpose.** The `RST` command reboots the module. It is only reachable once the module answers. (Not confirmed, if module responds it can help to speed up the scan)

Practical rules for scripts and manual reads:
- After any `ERR,1,4` or timeout, wait at least 70 s before the next request.
- Do not probe during the lock. Each probe is queued behind the blocked request.
- Read only registers listed in the filemaps for the stove model.

## Warning: do not scan unknown addresses

- Each unanswered address costs one lock and one reboot, about a minute each. A scan of thousands of unknown addresses means thousands of reboots, which takes days.
- The effect of repeated reboots on the module is unknown. It may wear the module, so do not run brute-force scans.
- Use approach C (UART) for unknown registers. Use approach A only with candidates from the panel test.

## Registers and slots

- Registers are read with `03<group><address>` and written with `05<group><address><data>` over `2WC`. Each record holds a value, a min and a max.
- Register read/write status is in `docs/REGISTERS.csv` and the filemaps. Read-only and read/write registers are listed there per stove model. The full table of registers with their R/W status is kept outside git.
- Schedule slots: H24 uses a `#<n>` slot index. A CCS write carries 71 elements. Slot formats are documented in `docs/SCHEDULING.md`.

## Safety rules

- Reads are the default. Never write an unknown register.
- Change one variable per experiment.
- Restore the original value after every setting change, and read back to confirm.
- On `["ERR","1","N"]` (module busy), wait for it to recover, if it doesn't you may need to reboot. Do not flood the module with reads.
- Snapshots taken with the stove off do not show live values. Confirm with a running snapshot before dropping high addresses.
- Reading non-existent records (e.g. water pressure on an Air-only stove, or DHW on a stove without a DHW circuit) can lock the module. Sometimes it recovers by itself. Otherwise reboot the module. After a freeze, restart the snapshot from the last good register with the same `--output` file.
