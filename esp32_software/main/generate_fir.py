import argparse
import math
from pathlib import Path


parser = argparse.ArgumentParser()
parser.add_argument("--sample-rate", type=int, required=True)
parser.add_argument("--decimation", type=int, required=True)
parser.add_argument("--cutoff", type=float, required=True)
parser.add_argument("--taps", type=int, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()

if args.sample_rate <= 0:
    parser.error("sample rate must be positive")
if args.decimation < 1:
    parser.error("decimation must be at least 1")
if args.taps < 3 or args.taps % 2 == 0:
    parser.error("tap count must be an odd integer of at least 3")
if not math.isfinite(args.cutoff):
    parser.error("cutoff must be finite")

output_nyquist = args.sample_rate / (2 * args.decimation)
if not 0 < args.cutoff < 2*output_nyquist:
    parser.error("cutoff shouldn't be too far above nyquist")

center = (args.taps - 1) / 2
normalized_cutoff = args.cutoff / args.sample_rate
taps = []

for i in range(args.taps):
    offset = i - center
    if offset == 0:
        ideal = 2 * normalized_cutoff
    else:
        ideal = math.sin(2 * math.pi * normalized_cutoff * offset) / (math.pi * offset)

    window = 0.54 - 0.46 * math.cos(2 * math.pi * i / (args.taps - 1))
    taps.append(ideal * window)

scale = sum(taps)
taps = [tap / scale for tap in taps]

args.output.parent.mkdir(parents=True, exist_ok=True)
with args.output.open("w", encoding="ascii") as header:
    header.write("#pragma once\n\n")
    header.write(f"#define ADC_FIR_DECIMATION {args.decimation}\n")
    header.write(f"#define ADC_FIR_TAP_COUNT {args.taps}\n\n")
    header.write("static const float adc_fir_taps[ADC_FIR_TAP_COUNT] = {\n")
    for tap in taps:
        header.write(f"    {tap:.10e}f,\n")
    header.write("};\n")
