import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import butter, hilbert, sosfiltfilt


DATA_DIR = Path(__file__).resolve().parent / "adc_data"
RESULTS_DIR = Path(__file__).resolve().parent / "shaker_up_to_10cm_results"
SAMPLE_RATE_HZ = 10_000
SPECTROGRAM_MAX_FREQUENCY_HZ = 100
ADC_FULL_SCALE = 4095
ADC_FULL_SCALE_V = 3.3
FEEDBACK_CAPACITANCE_F = 1000e-12
CHARGE_REFERENCE_PC = 1.0
PULSE_FREQUENCY_HZ = 25
BANDPASS_HALF_WIDTH_HZ = 10
ENVELOPE_SMOOTHING_SECONDS = 0.05
BACKGROUND_PERCENTILE = 30
NOISE_SIGMA_MULTIPLIER = 3
SIGNAL_FRACTION_THRESHOLD = 0.10
MAX_GAP_SECONDS = 0.10
MIN_CANDIDATE_SECONDS = 2.5
MAX_CANDIDATE_SECONDS = 3.8
EDGE_TRIM_SECONDS = 0.15
FILENAME_PATTERN = re.compile(
    r"soil_(\d+)cm_(?:day(\d+)_)?(\d+)\.csv$"
)
EXCLUDED_SOIL_HEIGHTS_CM = {10}


def load_adc_samples(file_path):
    with file_path.open(newline="") as data_file:
        samples = [
            int(value)
            for row in csv.reader(data_file)
            for value in row
            if value.strip()
        ]
    adc = np.asarray(samples, dtype=np.float64)
    if adc.size < 2 * SAMPLE_RATE_HZ:
        raise ValueError(f"{file_path.name} is too short to analyze.")
    if np.any((adc < 0) | (adc > ADC_FULL_SCALE)):
        raise ValueError(f"{file_path.name} contains ADC values outside 0-4095.")
    return adc


def bandpass_signals(adc):
    signal_v = (adc - np.mean(adc)) * (ADC_FULL_SCALE_V / ADC_FULL_SCALE)
    low_hz = PULSE_FREQUENCY_HZ - BANDPASS_HALF_WIDTH_HZ
    high_hz = PULSE_FREQUENCY_HZ + BANDPASS_HALF_WIDTH_HZ
    sos = butter(
        4,
        [low_hz, high_hz],
        btype="bandpass",
        fs=SAMPLE_RATE_HZ,
        output="sos",
    )

    padding = min(SAMPLE_RATE_HZ, signal_v.size - 1)
    padded_signal = np.pad(signal_v, (padding, padding), mode="reflect")
    filtered_padded = sosfiltfilt(sos, padded_signal)
    envelope_padded = np.abs(hilbert(filtered_padded))
    filtered = filtered_padded[padding:-padding]
    envelope = envelope_padded[padding:-padding]
    smoothing_samples = round(ENVELOPE_SMOOTHING_SECONDS * SAMPLE_RATE_HZ)
    smoothed_envelope = uniform_filter1d(
        envelope, size=smoothing_samples, mode="nearest"
    )
    return signal_v, filtered, envelope, smoothed_envelope


def find_pulse_interval(envelope, file_name):
    background_limit = np.percentile(envelope, BACKGROUND_PERCENTILE)
    background = envelope[envelope <= background_limit]
    background_median = np.median(background)
    noise_sigma = 1.4826 * np.median(np.abs(background - background_median))
    high_level = np.percentile(envelope, 99)
    threshold = background_median + max(
        NOISE_SIGMA_MULTIPLIER * noise_sigma,
        SIGNAL_FRACTION_THRESHOLD * (high_level - background_median),
    )

    above_threshold = envelope > threshold
    starts = np.flatnonzero(above_threshold & ~np.r_[False, above_threshold[:-1]])
    ends = np.flatnonzero(above_threshold & ~np.r_[above_threshold[1:], False]) + 1

    max_gap_samples = round(MAX_GAP_SECONDS * SAMPLE_RATE_HZ)
    merged_intervals = []
    for start, end in zip(starts, ends):
        if merged_intervals and start - merged_intervals[-1][1] <= max_gap_samples:
            merged_intervals[-1] = (merged_intervals[-1][0], end)
        else:
            merged_intervals.append((int(start), int(end)))

    min_samples = round(MIN_CANDIDATE_SECONDS * SAMPLE_RATE_HZ)
    max_samples = round(MAX_CANDIDATE_SECONDS * SAMPLE_RATE_HZ)
    candidates = [
        (start, end)
        for start, end in merged_intervals
        if min_samples <= end - start <= max_samples
    ]
    if len(candidates) != 1:
        raise ValueError(
            f"{file_name}: expected one {MIN_CANDIDATE_SECONDS:.1f}-"
            f"{MAX_CANDIDATE_SECONDS:.1f} s pulse candidate; found "
            f"{len(candidates)}. Check the recording or adjust detection settings."
        )

    candidate_start, candidate_end = candidates[0]
    trim_samples = round(EDGE_TRIM_SECONDS * SAMPLE_RATE_HZ)
    start = candidate_start + trim_samples
    end = candidate_end - trim_samples
    if end <= start:
        raise ValueError(f"{file_name}: pulse interval is too short after edge trim.")
    return start, end, threshold, candidate_start, candidate_end


def save_debug_plot(
    file_path,
    unfiltered_charge_pc,
    filtered_charge_pc,
    envelope_charge_pc,
    smoothed_envelope_charge_pc,
    start,
    end,
    threshold_pc,
    candidate_start,
    candidate_end,
    median_charge_pc,
):
    time_s = np.arange(unfiltered_charge_pc.size) / SAMPLE_RATE_HZ
    debug_dir = RESULTS_DIR / "debug_plots"
    debug_dir.mkdir(parents=True, exist_ok=True)

    figure, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True)
    axes[0].plot(time_s, unfiltered_charge_pc, linewidth=0.6)
    axes[0].set_ylabel("Unfiltered charge (DC removed, pC)")
    axes[0].set_title(file_path.stem)

    axes[1].plot(time_s, filtered_charge_pc, linewidth=0.7)
    axes[1].axhline(
        median_charge_pc,
        color="tab:purple",
        linestyle="-.",
        label=f"Pulse median envelope ({median_charge_pc:.2f} pC)",
    )
    axes[1].set_ylabel("Filtered charge (pC)")
    axes[1].legend(loc="upper right")

    axes[2].plot(
        time_s,
        envelope_charge_pc,
        linewidth=0.6,
        alpha=0.45,
        label="Analytic envelope",
    )
    axes[2].plot(
        time_s,
        smoothed_envelope_charge_pc,
        linewidth=1,
        label="Smoothed envelope (used for detection)",
    )
    axes[2].axhline(
        threshold_pc,
        color="tab:red",
        linestyle="--",
        label=f"Detection threshold ({threshold_pc:.2f} pC)",
    )
    axes[2].axhline(
        median_charge_pc,
        color="tab:purple",
        linestyle="-.",
        label=f"Pulse median envelope ({median_charge_pc:.2f} pC)",
    )
    axes[2].axvspan(
        candidate_start / SAMPLE_RATE_HZ,
        candidate_end / SAMPLE_RATE_HZ,
        color="tab:orange",
        alpha=0.18,
        label="Detected pulse candidate",
    )
    axes[2].axvspan(
        start / SAMPLE_RATE_HZ,
        end / SAMPLE_RATE_HZ,
        color="tab:green",
        alpha=0.22,
        label="Median measurement window (trimmed)",
    )
    axes[2].set_ylabel("Envelope charge (pC)")
    axes[2].set_xlabel("Time (s)")
    axes[2].legend(loc="upper right")

    for axis in axes:
        axis.grid(True, alpha=0.25)
    figure.tight_layout()
    output_path = debug_dir / f"{file_path.stem}_debug.png"
    figure.savefig(output_path, dpi=160)
    plt.close(figure)
    print(f"Saved {output_path}")


def save_spectrogram_plot(file_path, unfiltered_charge_pc):
    debug_dir = RESULTS_DIR / "debug_plots"
    debug_dir.mkdir(parents=True, exist_ok=True)

    figure, axis = plt.subplots(figsize=(12, 5))
    _, _, _, spectrogram = axis.specgram(
        unfiltered_charge_pc,
        NFFT=2048,
        Fs=SAMPLE_RATE_HZ,
        noverlap=1536,
        detrend="mean",
        scale="dB",
        mode="psd",
        cmap="magma",
    )
    axis.set(
        xlabel="Time (s)",
        ylabel="Frequency (Hz)",
        ylim=(0, SPECTROGRAM_MAX_FREQUENCY_HZ),
        title=f"{file_path.stem}: unfiltered signal spectrogram",
    )
    figure.colorbar(
        spectrogram,
        ax=axis,
        label="Power spectral density (dB pC²/Hz)",
    )
    figure.tight_layout()
    output_path = debug_dir / f"{file_path.stem}_spectrogram.png"
    figure.savefig(output_path, dpi=160)
    plt.close(figure)
    print(f"Saved {output_path}")


def analyze_trial(file_path, soil_height_cm, day_number, trial_number, debug=False):
    adc = load_adc_samples(file_path)
    unfiltered_v, filtered_v, envelope_v, smoothed_envelope_v = bandpass_signals(adc)
    charge_scale_pc_per_v = FEEDBACK_CAPACITANCE_F * 1e12
    unfiltered_charge_pc = unfiltered_v * charge_scale_pc_per_v
    envelope_charge_pc = smoothed_envelope_v * charge_scale_pc_per_v
    start, end, threshold, candidate_start, candidate_end = find_pulse_interval(
        envelope_charge_pc, file_path.name
    )
    median_charge_pc = (
        float(np.median(envelope_charge_pc[start:end]))
    )
    if median_charge_pc <= 0:
        raise ValueError(f"{file_path.name}: pulse median charge must be positive.")
    median_dbpc = 20 * np.log10(median_charge_pc / CHARGE_REFERENCE_PC)
    if debug:
        save_debug_plot(
            file_path,
            unfiltered_charge_pc,
            filtered_v * charge_scale_pc_per_v,
            envelope_v * charge_scale_pc_per_v,
            envelope_charge_pc,
            start,
            end,
            threshold,
            candidate_start,
            candidate_end,
            median_charge_pc,
        )
        save_spectrogram_plot(file_path, unfiltered_charge_pc)
    return {
        "soil_height_cm": soil_height_cm,
        "day": day_number,
        "trial": trial_number,
        "pulse_start_s": start / SAMPLE_RATE_HZ,
        "pulse_end_s": end / SAMPLE_RATE_HZ,
        "pulse_median_pC": median_charge_pc,
        "pulse_median_dBpC": median_dbpc,
        "threshold_pC": threshold,
    }


def summarize_trials(trials_by_height):
    summaries = []
    for height in sorted(trials_by_height):
        trials = trials_by_height[height]
        day_counts = {
            day: sum(trial["day"] == day for trial in trials)
            for day in (1, 2)
        }
        if len(trials) != 6 or any(count != 3 for count in day_counts.values()):
            raise ValueError(
                f"{height} cm: expected 3 trials on each of days 1 and 2; "
                f"found {day_counts}."
            )
        linear_values = np.array([trial["pulse_median_pC"] for trial in trials])
        db_values = np.array([trial["pulse_median_dBpC"] for trial in trials])
        summaries.append(
            {
                "soil_height_cm": height,
                "trial_count": len(trials),
                "mean_pC": float(np.mean(linear_values)),
                "std_pC": float(np.std(linear_values, ddof=1)),
                "mean_dBpC": float(np.mean(db_values)),
                "std_dB": float(np.std(db_values, ddof=1)),
            }
        )
    return summaries


def summarize_trials_by_day(trials_by_height):
    summaries = []
    for height in sorted(trials_by_height):
        for day in (1, 2):
            trials = [
                trial for trial in trials_by_height[height] if trial["day"] == day
            ]
            if len(trials) != 3:
                raise ValueError(
                    f"{height} cm, day {day}: expected 3 trials for "
                    f"within-day standard-deviation error bars; found {len(trials)}."
                )
            linear_values = np.array(
                [trial["pulse_median_pC"] for trial in trials]
            )
            db_values = np.array(
                [trial["pulse_median_dBpC"] for trial in trials]
            )
            summaries.append(
                {
                    "soil_height_cm": height,
                    "day": day,
                    "trial_count": len(trials),
                    "mean_pC": float(np.mean(linear_values)),
                    "std_pC": float(np.std(linear_values, ddof=1)),
                    "mean_dBpC": float(np.mean(db_values)),
                    "std_dB": float(np.std(db_values, ddof=1)),
                }
            )
    return summaries


def save_csv(file_path, fieldnames, rows):
    with file_path.open("w", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def plot_summary(summaries, show):
    heights = [summary["soil_height_cm"] for summary in summaries]
    plots = (
        ("mean_pC", "std_pC", "Median envelope charge (pC)", "pulse_amplitude_linear.png"),
        ("mean_dBpC", "std_dB", "Median envelope charge (dBpC)", "pulse_amplitude_db.png"),
    )
    for mean_key, std_key, y_label, file_name in plots:
        figure, axis = plt.subplots(figsize=(8, 5))
        axis.errorbar(
            heights,
            [summary[mean_key] for summary in summaries],
            yerr=[summary[std_key] for summary in summaries],
            fmt="o-",
            capsize=4,
        )
        axis.set(
            xlabel="Soil height above sensor (cm)",
            ylabel=y_label,
            title="25 Hz pulse charge vs. soil height (mean ± SD, n=6)",
        )
        axis.grid(True, alpha=0.3)
        figure.tight_layout()
        figure.savefig(RESULTS_DIR / file_name, dpi=200)
        if show:
            plt.show()
        plt.close(figure)
        print(f"Saved {RESULTS_DIR / file_name}")


def plot_day_comparison(summaries, show):
    plots = (
        ("mean_pC", "std_pC", "Median envelope charge (pC)", "day_comparison_linear.png"),
        ("mean_dBpC", "std_dB", "Median envelope charge (dBpC)", "day_comparison_db.png"),
    )
    for mean_key, std_key, y_label, file_name in plots:
        figure, axis = plt.subplots(figsize=(8, 5))
        for day in (1, 2):
            day_summaries = [summary for summary in summaries if summary["day"] == day]
            axis.errorbar(
                [summary["soil_height_cm"] for summary in day_summaries],
                [summary[mean_key] for summary in day_summaries],
                yerr=[summary[std_key] for summary in day_summaries],
                fmt="o-",
                capsize=4,
                label=f"Measurement session {day} (mean ± SD, n=3)",
            )
        axis.set(
            xlabel="Soil height above sensor (cm)",
            ylabel=y_label,
            title="25 Hz pulse charge vs. soil height by measurement session",
        )
        axis.grid(True, alpha=0.3)
        axis.legend()
        figure.tight_layout()
        figure.savefig(RESULTS_DIR / file_name, dpi=200)
        if show:
            plt.show()
        plt.close(figure)
        print(f"Saved {RESULTS_DIR / file_name}")


def main():
    parser = argparse.ArgumentParser(
        description="Measure 30 Hz pulse envelope amplitudes across soil heights."
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Display each plot after saving it.",
    )
    parser.add_argument(
        "--debug-plots",
        action="store_true",
        help="Save per-trial raw, filtered, and envelope pulse-detection plots.",
    )
    args = parser.parse_args()

    files = sorted(DATA_DIR.glob("soil_*cm_*.csv"))
    if not files:
        raise FileNotFoundError(f"No soil capture CSV files found in {DATA_DIR}.")

    trials_by_height = defaultdict(list)
    for file_path in files:
        match = FILENAME_PATTERN.fullmatch(file_path.name)
        if match is None:
            raise ValueError(f"Unexpected capture filename: {file_path.name}")
        height_text, day_text, trial_text = match.groups()
        height_cm = int(height_text)
        day_number = int(day_text) if day_text is not None else 1
        trial_number = int(trial_text)
        if height_cm in EXCLUDED_SOIL_HEIGHTS_CM:
            continue
        result = analyze_trial(
            file_path,
            height_cm,
            day_number,
            trial_number,
            debug=args.debug_plots,
        )
        trials_by_height[height_cm].append(result)
        print(
            f"{file_path.name}: {result['pulse_start_s']:.2f}-"
            f"{result['pulse_end_s']:.2f} s, "
            f"{result['pulse_median_pC']:.3f} pC "
            f"({result['pulse_median_dBpC']:.2f} dBpC)"
        )

    summaries = summarize_trials(trials_by_height)
    day_summaries = summarize_trials_by_day(trials_by_height)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    save_csv(
        RESULTS_DIR / "trial_amplitudes.csv",
        [
            "soil_height_cm",
            "day",
            "trial",
            "pulse_start_s",
            "pulse_end_s",
            "pulse_median_pC",
            "pulse_median_dBpC",
            "threshold_pC",
        ],
        [trial for height in sorted(trials_by_height) for trial in trials_by_height[height]],
    )
    save_csv(
        RESULTS_DIR / "height_summary.csv",
        [
            "soil_height_cm",
            "trial_count",
            "mean_pC",
            "std_pC",
            "mean_dBpC",
            "std_dB",
        ],
        summaries,
    )
    save_csv(
        RESULTS_DIR / "day_height_summary.csv",
        [
            "soil_height_cm",
            "day",
            "trial_count",
            "mean_pC",
            "std_pC",
            "mean_dBpC",
            "std_dB",
        ],
        day_summaries,
    )
    plot_summary(summaries, args.show)
    plot_day_comparison(day_summaries, args.show)
    print(f"Saved trial and height summaries in {RESULTS_DIR}")


if __name__ == "__main__":
    main()
