# Soft Mode

Soft Mode is an end-user quiet mode on the TiEmme NG01 AIRE control board. It lowers fan and auger speed to reduce noise. Source: NG01 AIRE manual (ES), p.40 and the Soft Mode menu entries on pp.15, 17, 22.

## How it works

When Soft Mode is active:

- Fan and auger speeds are based on power level 5, reduced by a programmable percentage.
- Each output has its own percentage:

| Output | Parameter |
|---|---|
| Combustion fan | P61 |
| Auger (sinfín) | P62 |
| Combustion fan 2 (if present) | P63 |
| Heating fan (if present) | P64 |
| Ducting fan (if present) | P65 |

- A value of `0` means that output is not reduced in Soft Mode.
- Heating and ducting fans are reduced in every operating state. Combustion fan and auger are reduced only in the Normal state.
- The display shows the message `Soft Mode`.

## Requirements and side effects

- The Soft Mode menu is shown only when at least one of P61–P65 is non-zero.
- If P61 or P62 is non-zero, the primary air regulator is disabled.

## How to enable

1. Set at least one of P61–P65 to a non-zero percentage (for example, P61 = 90).
2. Open the user menu. The **Soft Mode** entry appears after **Refill** and before **Carga**.
3. Activate Soft Mode from that entry.

While active, the display shows `Soft Mode`. To disable it, use the same menu entry.

## Example

P61 = 50 means that, in Soft Mode, the combustion fan runs at 50% below its power-5 speed.
