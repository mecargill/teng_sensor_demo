import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import butter, hilbert, sosfiltfilt

data_dir = Path(__file__).parent / "adc_data"
results_dir = Path(__file__).parent / "shaker_results"
data_files = {
    "no_soil.csv": "No soil",
    "1cm_soil.csv": "1 cm soil",
}
freqs = [
    1, 3, 5, 7, 10, 15, 20, 25, 27, 30, 32, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85,
    90, 100, 110, 120, 130, 140, 150, 160, 170, 180, 190, 200, 220, 240, 260, 280, 300,
    340, 380, 420, 500,
]
duration = 3
pause = 1
fs = 10000

c_fb = 1000e-12
full_scale = 2**12 - 1
full_scale_voltage = 3.3  # Estimate; not calibrated. COMPARE TO OTHER DATA WITH CAUTION. OP AMP WAS CHANGED. CAPACITOR WAS CHANGED.


def save_figure(figure, filename):
    results_dir.mkdir(parents=True, exist_ok=True)
    output_path = results_dir / filename
    figure.savefig(output_path, dpi=200, bbox_inches="tight")
    print(f"Saved {output_path}")


def load_data(file_path):
    raw = np.fromstring(file_path.read_text().replace("\n", ","), sep=",", dtype=int)
    q_pc = 1e12 * raw * (full_scale_voltage / full_scale) * c_fb
    #q_pc = raw * (1/75) * (1000/30)
    return q_pc - np.mean(q_pc)


def bandpass_envelope(signal, frequency, sample_rate=fs):
    half_width = max(0.5, frequency * 0.03)
    low_cutoff = max(0.5, frequency - half_width)
    high_cutoff = min(sample_rate / 2 - 0.1, frequency + half_width)
    sos = butter(
        4,
        [low_cutoff, high_cutoff],
        btype="bandpass",
        fs=sample_rate,
        output="sos",
    )
    filtered = sosfiltfilt(sos, signal)
    padding = min(2 * sample_rate, filtered.size - 1)
    padded = np.pad(filtered, (padding, padding), mode="reflect")
    envelope = np.abs(hilbert(padded))[padding:-padding]
    return filtered, envelope


def rolling_prefix(values):
    prefix = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    squared_prefix = np.concatenate(
        ([0.0], np.cumsum(values * values, dtype=np.float64))
    )
    return prefix, squared_prefix


def rolling_stats(prefix, squared_prefix, window, starts):
    means = (prefix[starts + window] - prefix[starts]) / window
    mean_squares = (
        squared_prefix[starts + window] - squared_prefix[starts]
    ) / window
    variances = np.maximum(0.0, mean_squares - means * means)
    return means, variances


def envelope_separation_score(
    on_mean, on_variance, off_mean, off_variance, on_samples, pause_samples
):
    cycle_samples = on_samples + pause_samples
    grand_mean = (
        on_samples * on_mean + pause_samples * off_mean
    ) / cycle_samples
    between_variance = (
        on_samples * (on_mean - grand_mean) ** 2
        + pause_samples * (off_mean - grand_mean) ** 2
    ) / cycle_samples
    within_variance = (
        on_samples * on_variance + pause_samples * off_variance
    ) / cycle_samples
    total_variance = between_variance + within_variance
    separation = np.divide(
        between_variance,
        total_variance,
        out=np.zeros_like(between_variance),
        where=total_variance > 0,
    )
    return np.sign(on_mean - off_mean) * separation


def score_offsets_for_rate(signal, frequencies, sample_rate, offsets):
    on_samples = int(round(duration * sample_rate))
    pause_samples = int(round(pause * sample_rate))
    cycle_samples = on_samples + pause_samples
    scores = np.zeros(offsets.size)
    context_samples = 2 * int(round(sample_rate))

    for pulse_index, frequency in enumerate(frequencies):
        starts = offsets + pulse_index * cycle_samples
        crop_start = max(0, int(starts[0]) - context_samples)
        crop_end = min(
            len(signal),
            int(starts[-1]) + cycle_samples + context_samples,
        )
        _, envelope = bandpass_envelope(
            signal[crop_start:crop_end], frequency, sample_rate
        )
        prefix, squared_prefix = rolling_prefix(envelope)
        starts -= crop_start
        on_mean, on_variance = rolling_stats(
            prefix, squared_prefix, on_samples, starts
        )
        off_mean, off_variance = rolling_stats(
            prefix, squared_prefix, pause_samples, starts + on_samples
        )
        scores += envelope_separation_score(
            on_mean,
            on_variance,
            off_mean,
            off_variance,
            on_samples,
            pause_samples,
        )
    return scores


def find_train_offset(signal, frequencies):
    """Fit the leading offset and a nearby effective sampling rate."""
    sample_rates = np.arange(fs - 200, fs + 201, 2, dtype=np.int64)
    offset_step = 20
    context_samples = 2 * fs
    schedules = []
    score_rows = []

    for sample_rate in sample_rates:
        on_samples = int(round(duration * sample_rate))
        pause_samples = int(round(pause * sample_rate))
        cycle_samples = on_samples + pause_samples
        extra_samples = len(signal) - len(frequencies) * cycle_samples
        if extra_samples < 0:
            schedules.append(None)
            score_rows.append(np.empty(0))
            continue
        offsets = np.arange(0, extra_samples + 1, offset_step, dtype=np.int64)
        schedules.append((on_samples, pause_samples, cycle_samples, offsets))
        score_rows.append(np.zeros(offsets.size))

    for pulse_index, frequency in enumerate(frequencies):
        valid_schedules = [
            (index, schedule)
            for index, schedule in enumerate(schedules)
            if schedule is not None
        ]
        absolute_starts = [
            int(schedule[3][0] + pulse_index * schedule[2])
            for _, schedule in valid_schedules
        ]
        absolute_ends = [
            int(schedule[3][-1] + (pulse_index + 1) * schedule[2])
            for _, schedule in valid_schedules
        ]
        crop_start = max(0, min(absolute_starts) - context_samples)
        crop_end = min(len(signal), max(absolute_ends) + context_samples)
        _, envelope = bandpass_envelope(
            signal[crop_start:crop_end], frequency
        )
        prefix, squared_prefix = rolling_prefix(envelope)

        for rate_index, (on_samples, pause_samples, cycle_samples, offsets) in valid_schedules:
            starts = offsets + pulse_index * cycle_samples - crop_start
            on_mean, on_variance = rolling_stats(
                prefix, squared_prefix, on_samples, starts
            )
            off_mean, off_variance = rolling_stats(
                prefix, squared_prefix, pause_samples, starts + on_samples
            )
            score_rows[rate_index] += envelope_separation_score(
                on_mean,
                on_variance,
                off_mean,
                off_variance,
                on_samples,
                pause_samples,
            )

    max_columns = max((row.size for row in score_rows), default=0)
    if max_columns == 0:
        raise ValueError("No candidate sample rate fits the recording.")
    score_grid = np.full((sample_rates.size, max_columns), np.nan)
    for rate_index, row in enumerate(score_rows):
        score_grid[rate_index, : row.size] = row

    rate_index, offset_index = np.unravel_index(
        np.nanargmax(score_grid), score_grid.shape
    )
    sample_rate = int(sample_rates[rate_index])
    on_samples, pause_samples, cycle_samples, coarse_offsets = schedules[rate_index]
    coarse_offset = int(coarse_offsets[offset_index])
    extra_samples = len(signal) - len(frequencies) * cycle_samples
    refine_start = max(0, coarse_offset - offset_step)
    refine_end = min(extra_samples, coarse_offset + offset_step)
    fine_offsets = np.arange(refine_start, refine_end + 1, dtype=np.int64)
    fine_scores = score_offsets_for_rate(
        signal, frequencies, sample_rate, fine_offsets
    )
    offset = int(fine_offsets[np.argmax(fine_scores)])
    return (
        sample_rate,
        offset,
        fine_scores.max(),
        score_grid,
        sample_rates,
        offset_step,
        on_samples,
        pause_samples,
        cycle_samples,
    )


def measure_pulse_amplitude(signal, frequency, start, end, sample_rate):
    context_samples = min(2 * sample_rate, start, len(signal) - end)
    crop_start = start - context_samples
    crop_end = end + context_samples
    filtered_context, envelope_context = bandpass_envelope(
        signal[crop_start:crop_end], frequency, sample_rate
    )
    active_start = start - crop_start
    active_end = active_start + end - start
    filtered_active = filtered_context[active_start:active_end]
    envelope_active = envelope_context[active_start:active_end]
    return float(np.mean(envelope_active)), filtered_active, envelope_active


def analyze_file(file_path, label, debug=False):
    signal = load_data(file_path)
    (
        sample_rate,
        offset,
        best_score,
        score_grid,
        rate_candidates,
        offset_step,
        on_samples,
        pause_samples,
        cycle_samples,
    ) = find_train_offset(signal, freqs)
    train_samples = len(freqs) * cycle_samples
    trailing_samples = len(signal) - offset - train_samples
    amplitudes = []

    print(
        f"{label}: fitted sample rate {sample_rate} Hz, "
        f"leading margin {offset} samples ({offset / sample_rate:.4f} s), "
        f"trailing margin {trailing_samples} samples "
        f"({trailing_samples / sample_rate:.4f} s), "
        f"mean separation score {best_score / len(freqs):.4f}"
    )
    if sample_rate in (rate_candidates[0], rate_candidates[-1]):
        print("  Warning: fitted sample rate is at the search limit.")

    if debug:
        figure, (score_ax, signal_ax) = plt.subplots(2, 1, figsize=(13, 8))
        masked_scores = np.ma.masked_invalid(score_grid / len(freqs))
        image = score_ax.imshow(
            masked_scores,
            aspect="auto",
            origin="lower",
            interpolation="nearest",
            extent=(
                -offset_step / 2,
                (score_grid.shape[1] - 0.5) * offset_step,
                rate_candidates[0] - 1,
                rate_candidates[-1] + 1,
            ),
        )
        score_ax.scatter(
            [offset],
            [sample_rate],
            color="red",
            marker="x",
            label="Selected fit",
        )
        score_ax.set(
            title=f"{label}: offset and sample-rate fit",
            xlabel="Candidate leading margin (samples)",
            ylabel="Effective sample rate (samples/s)",
        )
        score_ax.grid(True)
        score_ax.legend()
        figure.colorbar(image, ax=score_ax, label="Mean signed variance separation")

        stride = max(1, len(signal) // 200000)
        signal_time = np.arange(0, len(signal), stride) / sample_rate
        signal_ax.plot(signal_time, signal[::stride], linewidth=0.5, color="black")
        for pulse_index in range(len(freqs)):
            start = offset + pulse_index * cycle_samples
            end = start + on_samples
            pause_end = end + pause_samples
            signal_ax.axvspan(
                start / sample_rate,
                end / sample_rate,
                color="tab:blue",
                alpha=0.12,
                label="Expected active pulse" if pulse_index == 0 else None,
            )
            signal_ax.axvspan(
                end / sample_rate,
                pause_end / sample_rate,
                color="tab:gray",
                alpha=0.12,
                label="Expected pause" if pulse_index == 0 else None,
            )
        signal_ax.set(
            title=f"{label}: signal with fitted pulse boundaries",
            xlabel="Time (s)",
            ylabel="DC-removed charge (pC)",
        )
        signal_ax.grid(True)
        signal_ax.legend()
        figure.tight_layout()
        save_figure(figure, f"{file_path.stem}_alignment.png")

        columns = 6
        rows = int(np.ceil(len(freqs) / columns))
        filter_figure, filter_axes = plt.subplots(
            rows, columns, figsize=(18, rows * 2.2), sharex=True
        )
        filter_axes = np.asarray(filter_axes).ravel()

    for pulse_index, frequency in enumerate(freqs):
        start = offset + pulse_index * cycle_samples
        end = start + on_samples
        amplitude, filtered, envelope = measure_pulse_amplitude(
            signal, frequency, start, end, sample_rate
        )
        amplitudes.append(amplitude)

        if debug:
            print(
                f"  {frequency:>4} Hz: active [{start}, {end}), "
                f"pause [{end}, {end + pause_samples}), "
                f"mean envelope {amplitude:.3f} pC"
            )
            ax = filter_axes[pulse_index]
            stride = max(1, on_samples // 3000)
            pulse_time = np.arange(0, on_samples, stride) / sample_rate
            filtered_plot = filtered[::stride]
            envelope_plot = envelope[::stride]
            ax.plot(pulse_time, filtered_plot, linewidth=0.45, label="Bandpass")
            ax.plot(pulse_time, envelope_plot, color="tab:orange", linewidth=0.8, label="Envelope")
            ax.plot(pulse_time, -envelope_plot, color="tab:orange", linewidth=0.8)
            ax.set_title(f"{frequency} Hz: {amplitude:.1f} pC", fontsize=8)
            ax.grid(True, alpha=0.25)
            if pulse_index == 0:
                ax.legend(fontsize=6)

    if debug:
        for ax in filter_axes[len(freqs) :]:
            ax.set_visible(False)
        filter_figure.suptitle(f"{label}: per-pulse bandpass and envelope")
        filter_figure.supxlabel("Time within active pulse (s)")
        filter_figure.supylabel("Charge (pC)")
        filter_figure.tight_layout()
        save_figure(filter_figure, f"{file_path.stem}_filters.png")

    return np.asarray(amplitudes)


def main(debug=False):
    results = {}
    for filename, label in data_files.items():
        results[label] = analyze_file(data_dir / filename, label, debug)

    figure, ax = plt.subplots(figsize=(11, 6))
    for label, amplitudes in results.items():
        ax.semilogx(freqs, amplitudes, marker="o", label=label)
    ax.set(
        title="Frequency response",
        xlabel="Frequency (Hz)",
        ylabel="Mean bandpass-envelope amplitude (pC)",
    )
    ax.grid(True, which="both")
    ax.legend()
    figure.tight_layout()
    save_figure(figure, "frequency_response.png")
    plt.show()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--debug", action="store_true", help="Show alignment and filter diagnostics")
    args = parser.parse_args()
    main(args.debug)
