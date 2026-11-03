import argparse
import csv
from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from scipy.signal import butter, hilbert, sosfiltfilt, sosfreqz

C_inject = 15.55e-12
FS = 2000
BANDPASS_HALF_WIDTH_HZ = 20
FILTER_ORDER = 8
EDGE_TRIM_SECONDS = 0.25
SIGNAL_FREQUENCIES_HZ = (1, 100, 700)
SIGNAL_AMPLITUDES_VPP = (0.2, 1, 2, 4, 6)
AMPLITUDE_FILENAMES = {
    0.2: "0p2vpp",
    1: "1vpp",
    2: "2vpp",
    4: "4vpp",
    6: "6vpp",
}

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
RESULTS_DIR = BASE_DIR / "cal_results_bpf"


def read_samples(path: Path) -> np.ndarray:
    samples = np.fromstring(path.read_text().replace("\n", ","), sep=",", dtype=float)
    if samples.size == 0 or not np.all(np.isfinite(samples)):
        raise ValueError(f"{path} contains no valid finite ADC samples")
    return samples


def bandpass_and_measure(
    samples: np.ndarray, frequency_hz: int
) -> dict[str, np.ndarray | float]:
    time = np.arange(samples.size, dtype=float) / FS
    centered = samples - np.mean(samples)
    low_hz = max(0.1, frequency_hz - BANDPASS_HALF_WIDTH_HZ)
    high_hz = min(FS / 2 - 0.1, frequency_hz + BANDPASS_HALF_WIDTH_HZ)
    if low_hz >= high_hz:
        raise ValueError(
            f"Cannot create band-pass around {frequency_hz} Hz at {FS} Hz sample rate"
        )
    passband = (low_hz, high_hz)
    sos = butter(
        FILTER_ORDER,
        passband,
        btype="bandpass",
        fs=FS,
        output="sos",
    )
    filtered = sosfiltfilt(sos, centered)
    envelope = np.abs(hilbert(filtered))

    edge_trim = min(EDGE_TRIM_SECONDS, time[-1] / 4)
    measurement_window = (time >= edge_trim) & (time <= time[-1] - edge_trim)
    if not np.any(measurement_window):
        raise ValueError("Recording is too short after trimming filter edge effects")

    return {
        "time": time,
        "centered": centered,
        "filtered": filtered,
        "envelope": envelope,
        "amplitude_counts": float(np.mean(envelope[measurement_window])),
        "envelope_std_counts": float(np.std(envelope[measurement_window])),
        "filtered_rms_counts": float(np.sqrt(np.mean(filtered[measurement_window] ** 2))),
        "measurement_window": measurement_window,
        "sos": sos,
        "passband_hz": passband,
        "edge_trim_seconds": edge_trim,
    }


def plot_processing_stages(
    path: Path,
    frequency_hz: int,
    result: dict[str, np.ndarray | float],
) -> None:
    time = result["time"]
    centered = result["centered"]
    filtered = result["filtered"]
    envelope = result["envelope"]
    amplitude = float(result["amplitude_counts"])
    edge_trim = float(result["edge_trim_seconds"])
    passband = result["passband_hz"]
    sos = result["sos"]

    duration_to_plot = min(time[-1], 20 / frequency_hz)
    sample_limit = int(np.searchsorted(time, duration_to_plot, side="right"))
    step = max(1, sample_limit // 5000)
    plot_slice = slice(0, sample_limit, step)

    response_frequencies, response = sosfreqz(sos, worN=8192, fs=FS)
    response_db = 20 * np.log10(np.maximum(np.abs(response), 1e-12))
    fig, axes = plt.subplots(2, 2, figsize=(15, 9))
    raw_axis, filtered_axis, envelope_axis, response_axis = axes.flat

    raw_axis.plot(time[plot_slice], centered[plot_slice], linewidth=0.7)
    raw_axis.set(
        title="1. Raw samples, DC removed",
        xlabel="Time (s)",
        ylabel="ADC counts",
    )
    raw_axis.grid(True, alpha=0.3)

    filtered_axis.plot(
        time[plot_slice],
        filtered[plot_slice],
        linewidth=0.7,
        label="Filtered signal",
    )
    filtered_axis.plot(
        time[plot_slice],
        envelope[plot_slice],
        color="tab:orange",
        linewidth=0.9,
        label="Hilbert envelope",
    )
    filtered_axis.plot(
        time[plot_slice],
        -envelope[plot_slice],
        color="tab:orange",
        linewidth=0.9,
        label="Negative envelope",
    )
    filtered_axis.set(
        title="2. Band-pass signal with Hilbert envelope",
        xlabel="Time (s)",
        ylabel="ADC counts",
    )
    filtered_axis.grid(True, alpha=0.3)
    filtered_axis.legend()

    envelope_axis.plot(time, envelope, linewidth=0.7, label="Hilbert envelope")
    envelope_axis.axhline(
        amplitude,
        color="tab:red",
        linestyle="--",
        label=f"Mean amplitude: {amplitude:.2f} counts",
    )
    envelope_axis.axvspan(0, edge_trim, color="0.8", alpha=0.5, label="Edge trim")
    envelope_axis.axvspan(time[-1] - edge_trim, time[-1], color="0.8", alpha=0.5)
    envelope_axis.set(
        title="3. Envelope and measured average",
        xlabel="Time (s)",
        ylabel="ADC peak counts",
    )
    envelope_axis.grid(True, alpha=0.3)
    envelope_axis.legend()

    response_axis.plot(response_frequencies, response_db)
    response_axis.axvspan(*passband, color="tab:green", alpha=0.15)
    response_axis.set(
        title=f"4. Butterworth band-pass response (order {FILTER_ORDER})",
        xlabel="Frequency (Hz)",
        ylabel="Magnitude (dB)",
        xlim=(0, min(FS / 2, max(150, frequency_hz + 3 * BANDPASS_HALF_WIDTH_HZ))),
        ylim=(-100, 5),
    )
    response_axis.grid(True, alpha=0.3)

    fig.suptitle(f"{path.name} — expected drive frequency {frequency_hz} Hz")
    fig.tight_layout()
    plt.show()
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze charge-amplifier calibration sweeps with a drive-frequency band-pass."
    )
    parser.add_argument(
        "--debug",
        nargs="?",
        const="all",
        metavar="CSV_FILE",
        help="show filter and envelope plots for every capture or a selected CSV filename",
    )
    args = parser.parse_args()

    capture_paths = [
        DATA_DIR / f"cal{frequency_hz}hz_{AMPLITUDE_FILENAMES[amplitude_vpp]}.csv"
        for frequency_hz in SIGNAL_FREQUENCIES_HZ
        for amplitude_vpp in SIGNAL_AMPLITUDES_VPP
    ]
    valid_debug_files = {path.name for path in capture_paths}
    if args.debug not in (None, "all") and args.debug not in valid_debug_files:
        parser.error(
            f"unknown capture {args.debug!r}; choose one of: "
            + ", ".join(sorted(valid_debug_files))
        )

    RESULTS_DIR.mkdir(exist_ok=True)
    rows = []
    for frequency_hz in SIGNAL_FREQUENCIES_HZ:
        for amplitude_vpp in SIGNAL_AMPLITUDES_VPP:
            path = DATA_DIR / (
                f"cal{frequency_hz}hz_{AMPLITUDE_FILENAMES[amplitude_vpp]}.csv"
            )
            samples = read_samples(path)
            result = bandpass_and_measure(samples, frequency_hz)
            should_debug = args.debug == "all" or args.debug == path.name
            if should_debug:
                plot_processing_stages(path, frequency_hz, result)

            rows.append(
                {
                    "file": path.name,
                    "drive_frequency_hz": frequency_hz,
                    "bandpass_low_hz": result["passband_hz"][0],
                    "bandpass_high_hz": result["passband_hz"][1],
                    "voltage_vpp": amplitude_vpp,
                    "injected_charge_peak_pc": C_inject * amplitude_vpp / 2 / 1e-12,
                    "envelope_mean_counts": result["amplitude_counts"],
                    "envelope_std_counts": result["envelope_std_counts"],
                    "filtered_rms_counts": result["filtered_rms_counts"],
                    "clipped_samples": int(
                        np.count_nonzero((samples <= 0) | (samples >= 4095))
                    ),
                }
            )

    summary_rows = []
    for frequency_hz in SIGNAL_FREQUENCIES_HZ:
        points = [
            row
            for row in rows
            if row["drive_frequency_hz"] == frequency_hz
            and row["clipped_samples"] == 0
        ]
        charge = np.array([row["injected_charge_peak_pc"] for row in points])
        amplitude = np.array([row["envelope_mean_counts"] for row in points])
        slope, intercept = np.polyfit(charge, amplitude, 1)
        fitted = slope * charge + intercept
        total_sum_squares = np.sum((amplitude - amplitude.mean()) ** 2)
        r_squared = 1 - np.sum((amplitude - fitted) ** 2) / total_sum_squares
        summary_rows.append(
            {
                "drive_frequency_hz": frequency_hz,
                "adc_counts_per_pc": slope,
                "noise_floor_intercept_counts": intercept,
                "r_squared": r_squared,
                "points_included": len(points),
                "points_total": len(SIGNAL_AMPLITUDES_VPP),
            }
        )
        for row in rows:
            if row["drive_frequency_hz"] == frequency_hz:
                row["noise_floor_corrected_counts"] = (
                    row["envelope_mean_counts"] - intercept
                )
        print(
            f"{frequency_hz} Hz: {slope:.2f} counts/pC, "
            f"noise-floor intercept {intercept:.2f} counts, "
            f"R^2={r_squared:.3f}; {len(points)}/{len(SIGNAL_AMPLITUDES_VPP)} "
            "unclipped points included"
        )

    results_path = RESULTS_DIR / "calibration_results.csv"
    with results_path.open("w", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    summary_path = RESULTS_DIR / "calibration_summary.csv"
    with summary_path.open("w", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=summary_rows[0].keys())
        writer.writeheader()
        writer.writerows(summary_rows)

    fig, axes = plt.subplots(1, len(SIGNAL_FREQUENCIES_HZ), figsize=(15, 5))
    for axis, summary in zip(axes, summary_rows):
        frequency_hz = summary["drive_frequency_hz"]
        points = [row for row in rows if row["drive_frequency_hz"] == frequency_hz]
        usable = [row for row in points if row["clipped_samples"] == 0]
        clipped = [row for row in points if row["clipped_samples"] != 0]
        axis.scatter(
            [row["injected_charge_peak_pc"] for row in usable],
            [row["envelope_mean_counts"] for row in usable],
            label="Unclipped",
        )
        if clipped:
            axis.scatter(
                [row["injected_charge_peak_pc"] for row in clipped],
                [row["envelope_mean_counts"] for row in clipped],
                marker="x",
                label="Clipped (excluded from fit)",
            )
        max_charge = max(row["injected_charge_peak_pc"] for row in points)
        charge_fit = np.linspace(0, max_charge, 100)
        axis.plot(
            charge_fit,
            summary["adc_counts_per_pc"] * charge_fit
            + summary["noise_floor_intercept_counts"],
            label=(
                f"{summary['adc_counts_per_pc']:.2f} counts/pC, "
                f"intercept {summary['noise_floor_intercept_counts']:.1f}"
            ),
        )
        axis.set(
            title=f"{frequency_hz} Hz",
            xlabel="Injected peak charge (pC)",
            ylabel="Mean envelope amplitude (ADC counts)",
        )
        axis.grid(True, alpha=0.3)
        axis.legend(fontsize="small")

    fig.tight_layout()
    plot_path = RESULTS_DIR / "calibration.png"
    fig.savefig(plot_path, dpi=160)
    plt.close(fig)
    print(f"Results: {results_path}")
    print(f"Summary: {summary_path}")
    print(f"Plot: {plot_path}")


if __name__ == "__main__":
    main()
