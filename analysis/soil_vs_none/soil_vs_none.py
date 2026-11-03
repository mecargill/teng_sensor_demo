from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from scipy.integrate import cumulative_trapezoid
from scipy.signal import butter, hilbert, sosfiltfilt
# =======================================================================
# Utility functions used throughout
# =======================================================================

adc_cal_v = [0, 1.119, 1.645, 2.177, 3.292]
adc_cal_num = [0, 1233.9, 1857.3, 2497, 4095]
C = 30e-12  # 30pF

signal_freq = 260  # Hz
pulse_band_width = 20  # Hz on either side of the expected pulse frequency
envelope_smoothing_seconds = 0.1
minimum_pulse_seconds = 0.2
buffer_seconds = 0.1
electrometer_histogram_bins = 512
DBG_MODE = True
results_dir = Path(__file__).resolve().parent / "soil_vs_none_results"
results_dir.mkdir(exist_ok=True)

fs = 2000  # Hz
bb_paths = {
    "No soil":"adc_data/new_stand_aluminum_foil_and_pc_30pC",
    "10g soil":"adc_data/10g_soil_test1",
    "Filled with soil":"adc_data/full_soil-ampamallerissignal"
}

electrometer_fs = 2500  # Hz
electrometer_paths = {
    "No soil": Path(".") / "electrometer_data" / "air_sampling rate 2500.data",
    "10g soil": Path(".") / "electrometer_data" / "soil_test 1_sr 2500.data",
    "Filled with soil": Path(".") / "electrometer_data" / "soil_test 2 _sr 2500.data",
}


assert buffer_seconds * 2 <= minimum_pulse_seconds
"""
def adc_to_charge(adc_arr):
    # Assumes frequency is above cutoff, so gain is 1/C.
    v = np.interp(adc_arr, adc_cal_num, adc_cal_v)
    return v * C
"""
def adc_to_charge(adc_arr):
    return 1e-12*adc_arr/75

def get_pulse_envelope(q, fs):
    pulse_band = (signal_freq - pulse_band_width, signal_freq + pulse_band_width)
    sos = butter(4, pulse_band, btype="bandpass", fs=fs, output="sos")
    pulse_signal = sosfiltfilt(sos, q)
    envelope = np.abs(hilbert(pulse_signal))
    smoothing_samples = round(envelope_smoothing_seconds * fs)
    smoothed_envelope = np.convolve(
        envelope, np.ones(smoothing_samples) / smoothing_samples, mode="same"
    )
    return pulse_signal, envelope, smoothed_envelope


def find_pulses(envelope, threshold, fs):
    above_threshold = envelope > threshold
    starts = np.where(above_threshold & ~np.r_[False, above_threshold[:-1]])[0]
    ends = np.where(above_threshold & ~np.r_[above_threshold[1:], False])[0] + 1
    minimum_samples = round(minimum_pulse_seconds * fs)
    buffer_samples = round(buffer_seconds * fs)
    intervals = []
    for start, end in zip(starts, ends):
        trimmed_start = start + buffer_samples
        trimmed_end = end - buffer_samples
        if trimmed_end - trimmed_start >= minimum_samples:
            intervals.append((trimmed_start, trimmed_end))
    return intervals


def pooled_pulse_envelope_median(envelope, intervals):
    if not intervals:
        return None
    pulse_samples = np.concatenate(
        [envelope[start:end] for start, end in intervals]
    )
    return np.median(pulse_samples)


def otsu_envelope_threshold(envelope):
    histogram, edges = np.histogram(envelope, bins=electrometer_histogram_bins)
    centers = (edges[:-1] + edges[1:]) / 2
    lower_weight = np.cumsum(histogram)
    upper_weight = np.cumsum(histogram[::-1])[::-1]
    lower_mean = np.cumsum(histogram * centers) / np.maximum(lower_weight, 1)
    upper_mean = (
        np.cumsum((histogram * centers)[::-1])
        / np.maximum(np.cumsum(histogram[::-1]), 1)
    )[::-1]
    between_class_variance = (
        lower_weight[:-1]
        * upper_weight[1:]
        * (lower_mean[:-1] - upper_mean[1:]) ** 2
    )
    split_index = int(np.argmax(between_class_variance))
    return (centers[split_index] + centers[split_index + 1]) / 2


# =======================================================================
# Compare the breadboard readings (CHARGE) with different levels of soil
# =======================================================================

fig, axes = plt.subplots(len(bb_paths), 2, figsize=(14, 10), squeeze=False)

recordings = {}

for title, csv_path in bb_paths.items():
    with open(csv_path + ".csv", 'r') as file:
        flat_data = file.read().replace('\n', ',')

    arr = np.fromstring(flat_data, sep=',', dtype=int)
    calibrated_charge = adc_to_charge(arr)
    q = calibrated_charge - np.mean(calibrated_charge)
    pulse_signal, envelope, smoothed_envelope = get_pulse_envelope(q, fs)
    recordings[title] = (
        arr,
        calibrated_charge,
        q,
        pulse_signal,
        envelope,
        smoothed_envelope,
    )


print(
    f"{'Condition':<20} {'Candidates':>11} {'Threshold (pC)':>16} "
    f"{'Pooled median envelope (pC)':>28}"
)

debug_results = {}
adc_amplitudes_pc = {}
for i, (
    title,
    (raw_adc, calibrated_charge, q, pulse_signal, envelope, smoothed_envelope),
) in enumerate(recordings.items()):
    pulse_threshold = otsu_envelope_threshold(smoothed_envelope)
    pulse_intervals = find_pulses(smoothed_envelope, pulse_threshold, fs)
    debug_results[title] = (
        raw_adc,
        calibrated_charge,
        q,
        pulse_signal,
        envelope,
        smoothed_envelope,
        pulse_intervals,
        pulse_threshold,
    )
    pooled_median = pooled_pulse_envelope_median(envelope, pulse_intervals)
    adc_amplitudes_pc[title] = (
        pooled_median / 1e-12 if pooled_median is not None else None
    )
    amplitude_summary = (
        f"{adc_amplitudes_pc[title]:.3f}"
        if adc_amplitudes_pc[title] is not None
        else "N/A"
    )
    print(
        f"{title:<20} {len(pulse_intervals):>11} "
        f"{pulse_threshold / 1e-12:16.6f} {amplitude_summary:>28}"
    )

    t = np.arange(len(q)) / fs
    axes[i, 0].plot(t, q / 1e-12, linewidth=0.8)
    axes[i, 0].set_title(f"{title} - before pulse-band filter")
    axes[i, 0].set_ylabel("Centered charge (pC)")
    axes[i, 0].set_xlabel("Time (s)")

    axes[i, 1].plot(t, pulse_signal / 1e-12, linewidth=0.8)
    for start, end in pulse_intervals:
        axes[i, 1].axvspan(start / fs, end / fs, color="tab:red", alpha=0.2)
    axes[i, 1].set_title(
        f"{title} - filtered signal; pooled median pulse envelope: "
        f"{amplitude_summary} pC"
    )
    axes[i, 1].set_ylabel("Pulse-band charge (pC)")
    axes[i, 1].set_xlabel("Time (s)")

plt.tight_layout()

electrometer_recordings = {}
for title, path in electrometer_paths.items():
    time_current = np.loadtxt(path, delimiter="\t")
    t, current = time_current.T
    charge = cumulative_trapezoid(current, x=t, initial=0)
    
    pulse_signal, envelope, smoothed_envelope = get_pulse_envelope(
        charge, electrometer_fs
    )
    electrometer_recordings[title] = (
        t,
        current,
        charge,
        pulse_signal,
        envelope,
        smoothed_envelope,
    )

electrometer_fig, electrometer_axes = plt.subplots(
    len(electrometer_paths), 2, figsize=(14, 10), squeeze=False
)
electrometer_debug_results = {}
electrometer_amplitudes_pc = {}


print(
    f"{'Electrometer condition':<24} {'Candidates':>11} "
    f"{'Threshold (pC)':>16} {'Pooled median envelope (pC)':>34}"
)

for i, (title, recording) in enumerate(electrometer_recordings.items()):
    t, current, charge, pulse_signal, envelope, smoothed_envelope = recording
    electrometer_threshold = otsu_envelope_threshold(smoothed_envelope)
    pulse_intervals = find_pulses(
        smoothed_envelope, electrometer_threshold, electrometer_fs
    )
    pooled_median = pooled_pulse_envelope_median(envelope, pulse_intervals)
    electrometer_amplitudes_pc[title] = (
        pooled_median * 1e12 if pooled_median is not None else None
    )
    median_amplitude = (
        f"{electrometer_amplitudes_pc[title]:.6f}"
        if electrometer_amplitudes_pc[title] is not None
        else "N/A"
    )
    print(
        f"{title:<24} {len(pulse_intervals):>11} "
        f"{electrometer_threshold * 1e12:16.6f} {median_amplitude:>34}"
    )
    histogram, edges = np.histogram(
        smoothed_envelope * 1e12, bins=electrometer_histogram_bins
    )
    electrometer_debug_results[title] = (
        t,
        current,
        charge,
        pulse_signal,
        envelope,
        smoothed_envelope,
        pulse_intervals,
        electrometer_threshold,
        histogram,
        edges,
    )

    electrometer_axes[i, 0].plot(t, charge / 1e-12, linewidth=0.7)
    electrometer_axes[i, 0].set_title(f"{title} - integrated current")
    electrometer_axes[i, 0].set_ylabel("Cumulative charge (pC)")
    electrometer_axes[i, 0].set_xlabel("Time (s)")

    electrometer_axes[i, 1].plot(t, pulse_signal / 1e-12, linewidth=0.8)
    electrometer_axes[i, 1].set_title(
        f"{title} - filtered signal; "
        f"pooled median pulse envelope: {median_amplitude} pC"
    )
    electrometer_axes[i, 1].set_ylabel("Band-pass charge (pC)")
    electrometer_axes[i, 1].set_xlabel("Time (s)")
    for start, end in pulse_intervals:
        for ax in electrometer_axes[i]:
            ax.axvspan(
                start / electrometer_fs,
                end / electrometer_fs,
                color="tab:red",
                alpha=0.2,
            )

electrometer_fig.tight_layout()

soil_levels = list(bb_paths)
soil_positions = np.arange(len(soil_levels))
adc_positions = []
adc_values = []
electrometer_positions = []
electrometer_values = []
for position, title in zip(soil_positions, soil_levels):
    adc_value = adc_amplitudes_pc[title]
    if adc_value is not None:
        adc_positions.append(position - 0.08)
        adc_values.append(adc_value)
    electrometer_value = electrometer_amplitudes_pc[title]
    if electrometer_value is not None:
        electrometer_positions.append(position + 0.08)
        electrometer_values.append(electrometer_value)

summary_fig, summary_ax = plt.subplots(figsize=(8, 5))
electrometer_ax = summary_ax.twinx()
adc_line, = summary_ax.plot(
    adc_positions,
    adc_values,
    marker="o",
    linestyle="-",
    label="ADC charge amplitude",
)
electrometer_line, = electrometer_ax.plot(
    electrometer_positions,
    electrometer_values,
    marker="s",
    linestyle="-",
    color="tab:orange",
    label="Electrometer charge amplitude",
)
summary_ax.set_xticks(soil_positions, soil_levels)
summary_ax.set_xlabel("Soil level")
summary_ax.set_ylabel("ADC charge transfer amplitude (pC)")
electrometer_ax.set_ylabel("Electrometer charge transfer amplitude (pC)")
summary_ax.set_title("Charge-transfer amplitude vs. soil level")
summary_ax.grid(True, alpha=0.3)
summary_ax.legend(
    [adc_line, electrometer_line],
    [adc_line.get_label(), electrometer_line.get_label()],
    loc="best",
)
summary_fig.tight_layout()

fig.savefig(results_dir / "adc_signal_comparison.png", dpi=180)
electrometer_fig.savefig(results_dir / "electrometer_signal_comparison.png", dpi=180)
summary_fig.savefig(results_dir / "charge_amplitude_vs_soil.png", dpi=180)

if DBG_MODE:
    debug_fig, debug_axes = plt.subplots(
        len(debug_results), 5, figsize=(18, 12), squeeze=False
    )
    debug_fig.suptitle("Signal processing chain diagnostics", fontsize=14)

    for i, (
        title,
        (
            raw_adc,
            calibrated_charge,
            q,
            pulse_signal,
            envelope,
            smoothed_envelope,
            pulse_intervals,
            pulse_threshold,
        ),
    ) in enumerate(debug_results.items()):
        t = np.arange(len(raw_adc)) / fs
        debug_axes[i, 0].plot(t, raw_adc, linewidth=0.7)
        debug_axes[i, 0].set_title(f"{title}: raw ADC")
        debug_axes[i, 0].set_ylabel("ADC counts")

        debug_axes[i, 1].plot(t, calibrated_charge / 1e-12, linewidth=0.7)
        debug_axes[i, 1].set_title("ADC calibration")
        debug_axes[i, 1].set_ylabel("Charge (pC)")

        debug_axes[i, 2].plot(t, q / 1e-12, linewidth=0.7)
        debug_axes[i, 2].set_title("Mean removed")
        debug_axes[i, 2].set_ylabel("Charge (pC)")

        debug_axes[i, 3].plot(t, pulse_signal / 1e-12, linewidth=0.7)
        debug_axes[i, 3].set_title(
            f"{signal_freq - pulse_band_width}-{signal_freq + pulse_band_width} Hz band-pass"
        )
        debug_axes[i, 3].set_ylabel("Charge (pC)")

        debug_axes[i, 4].plot(
            t, envelope / 1e-12, alpha=0.55, linewidth=0.7, label="Hilbert envelope"
        )
        debug_axes[i, 4].plot(
            t,
            smoothed_envelope / 1e-12,
            linewidth=1,
            label=f"{envelope_smoothing_seconds:g} s smoothed",
        )
        debug_axes[i, 4].axhline(
            pulse_threshold / 1e-12,
            color="black",
            linestyle="--",
            linewidth=1,
            label="Shared detection floor",
        )
        for start, end in pulse_intervals:
            debug_axes[i, 4].axvspan(
                start / fs, end / fs, color="tab:red", alpha=0.2
            )
        debug_axes[i, 4].set_title("Envelope and pulse detection")
        debug_axes[i, 4].set_ylabel("Amplitude (pC)")
        debug_axes[i, 4].legend(loc="upper right", fontsize="x-small")

        for ax in debug_axes[i]:
            ax.set_xlabel("Time (s)")

    debug_fig.tight_layout()
    debug_fig.savefig(results_dir / "adc_processing_debug.png", dpi=180)

    electrometer_debug_fig, electrometer_debug_axes = plt.subplots(
        len(electrometer_debug_results), 5, figsize=(20, 12), squeeze=False
    )
    electrometer_debug_fig.suptitle(
        "Electrometer current-to-charge processing", fontsize=14
    )

    for i, (
        title,
        (
            t,
            current,
            charge,
            pulse_signal,
            envelope,
            smoothed_envelope,
            pulse_intervals,
            electrometer_threshold,
            histogram,
            histogram_edges,
        ),
    ) in enumerate(electrometer_debug_results.items()):
        electrometer_debug_axes[i, 0].plot(
            t, current / 1e-12, linewidth=0.7
        )
        electrometer_debug_axes[i, 0].set_title(f"{title}: raw current")
        electrometer_debug_axes[i, 0].set_ylabel("Current (pA)")

        electrometer_debug_axes[i, 1].plot(
            t, charge / 1e-12, linewidth=0.7
        )
        electrometer_debug_axes[i, 1].set_title("Integrated current")
        electrometer_debug_axes[i, 1].set_ylabel("Charge (pC)")

        electrometer_debug_axes[i, 2].plot(
            t, pulse_signal / 1e-12, linewidth=0.7
        )
        electrometer_debug_axes[i, 2].set_title(
            f"{signal_freq - pulse_band_width}-"
            f"{signal_freq + pulse_band_width} Hz band-pass"
        )
        electrometer_debug_axes[i, 2].set_ylabel("Charge (pC)")

        electrometer_debug_axes[i, 3].plot(
            t,
            envelope / 1e-12,
            alpha=0.55,
            linewidth=0.7,
            label="Hilbert envelope",
        )
        electrometer_debug_axes[i, 3].plot(
            t,
            smoothed_envelope / 1e-12,
            linewidth=1,
            label=f"{envelope_smoothing_seconds:g} s smoothed",
        )
        electrometer_debug_axes[i, 3].axhline(
            electrometer_threshold / 1e-12,
            color="black",
            linestyle="--",
            linewidth=1,
            label="Otsu threshold",
        )
        electrometer_debug_axes[i, 3].set_title("Charge envelope and candidate regions")
        electrometer_debug_axes[i, 3].set_ylabel("Amplitude (pC)")
        electrometer_debug_axes[i, 3].legend(loc="upper right", fontsize="x-small")

        electrometer_debug_axes[i, 4].stairs(
            histogram, histogram_edges, fill=True, alpha=0.5
        )
        electrometer_debug_axes[i, 4].axvline(
            electrometer_threshold / 1e-12,
            color="black",
            linestyle="--",
            linewidth=1,
            label=f"Threshold: {electrometer_threshold / 1e-12:.6g} pC",
        )
        electrometer_debug_axes[i, 4].set_title("Smoothed-envelope distribution")
        electrometer_debug_axes[i, 4].set_xlabel("Amplitude (pC)")
        electrometer_debug_axes[i, 4].set_ylabel("Samples")
        electrometer_debug_axes[i, 4].legend(fontsize="x-small")

        for start, end in pulse_intervals:
            electrometer_debug_axes[i, 3].axvspan(
                start / electrometer_fs,
                end / electrometer_fs,
                color="tab:red",
                alpha=0.2,
            )
        for ax in electrometer_debug_axes[i]:
            if ax is not electrometer_debug_axes[i, 4]:
                ax.set_xlabel("Time (s)")

    electrometer_debug_fig.tight_layout()
    electrometer_debug_fig.savefig(
        results_dir / "electrometer_processing_debug.png", dpi=180
    )

plt.show()