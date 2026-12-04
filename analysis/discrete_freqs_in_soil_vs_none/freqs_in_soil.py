from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from scipy.integrate import cumulative_trapezoid
from scipy.signal import butter, hilbert, sosfiltfilt
import argparse

pulse_band_width = 9  # Hz on either side of the expected pulse frequency
envelope_smoothing_seconds = 0.1
minimum_pulse_seconds = 1
buffer_seconds = 0.05
low_freq_transient_omit_seconds = 0.75 #on both beginning and end
electrometer_histogram_bins = 512
results_dir = Path(__file__).resolve().parent / "freqs_in_soil_results"
results_dir.mkdir(exist_ok=True)
data_folder = Path(__file__).resolve().parent / "adc_data"

fs = 10e3  # Hz

freqs = [10, 50, 100, 200, 400, 800, 1500, 3000]
soil_contents = ["no_soil", "soil"]
soil_to_labels = {
    "no_soil":"No Soil",
    "soil":"Filled With Soil"
}
fname = "{}_{}hz.csv" #should be formatted as .format(soil_content, freq)

def parse_args():
    parser = argparse.ArgumentParser(description="Analyze ADC data")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug mode",
    )
    parser.add_argument(
        "--results",
        action="store_true",
        help="Plot pooled median pulse amplitude versus frequency",
    )
    parser.add_argument(
        "--save-figs",
        action="store_true",
        help="Save figures created by the selected plot modes",
    )
    return parser.parse_args()


# =======================================================================
# Utility functions used throughout
# =======================================================================


def adc_to_charge(adc_arr):
    #this is from the results in cal_30pF - 30pF feedback was used here - 
    # this will be innacurate for low frequencies, but those didn't produce a response anyways
    return 1e-12*adc_arr/75

def get_pulse_envelope(q, signal_freq, fs, nharmonics=3):
    pulse_band = (signal_freq - pulse_band_width, signal_freq + pulse_band_width)
    if pulse_band[0] <= 60 and pulse_band[1] >= 60:
        print("WARN: harmonic band overlaps with 60 Hz")
    sos = butter(8, pulse_band, btype="bandpass", fs=fs, output="sos")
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
    #this takes the cumulative sum and the cumulative average in both direction
    #then, it calculates the between-class variance for each possible threshold and selects the 
    # threshold that maximizes it. T
    #the between class variance formula is
    # sigma^2 = w0 * w1 * (mu0 - mu1)^2
    # where w0 and w1 are the weights of the two classes, and mu0 and mu1 are their means.
    # this looks for where the means are far apart, preferring equally distributed classes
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

def analyze_recording(soil_content, freq):
    with open(data_folder / fname.format(soil_content, freq), "r") as f:
        flat_data = f.read().replace("\n", ",")
        arr = np.fromstring(flat_data, sep=',', dtype=int)
        q_pc = adc_to_charge(arr) * 1e12
        
    
    filtered, envelope, smoothed_envelope = get_pulse_envelope(q_pc, freq, fs)
    if freq < 50:
        #the filters cause some transients in this range
        transient_samples = int(low_freq_transient_omit_seconds * fs)
        q_pc = q_pc[transient_samples:-transient_samples]  # trim the initial and final transients
        filtered = filtered[transient_samples:-transient_samples]  # trim the initial and final transients
        envelope = envelope[transient_samples:-transient_samples]
        smoothed_envelope = smoothed_envelope[transient_samples:-transient_samples]
    t = np.arange(len(filtered)) / fs
    threshold = otsu_envelope_threshold(envelope)
    intervals = find_pulses(smoothed_envelope, threshold, fs)
    pooled_median = pooled_pulse_envelope_median(envelope, intervals)
    return (
        t,
        q_pc,
        filtered,
        envelope,
        smoothed_envelope,
        threshold,
        intervals,
        pooled_median,
    )


def debug(save_figs=False):
    fig_raw, raw_axes = plt.subplots(
        len(freqs), len(soil_contents), figsize=(16, 24), sharex=False, squeeze=False
    )
    fig_filtered, filtered_axes = plt.subplots(
        len(freqs), len(soil_contents), figsize=(16, 24), sharex=False, squeeze=False
    )
    fig_spectrogram, spectrogram_axes = plt.subplots(
        len(freqs), len(soil_contents), figsize=(16, 24), squeeze=False
    )

    for column, soil_content in enumerate(soil_contents):
        raw_axes[0, column].set_title(soil_content)
        filtered_axes[0, column].set_title(soil_content)
        spectrogram_axes[0, column].set_title(soil_content)

    for row, freq in enumerate(freqs):
        for column, soil_content in enumerate(soil_contents):
            (
                t,
                q_pc,
                filtered,
                envelope,
                smoothed_envelope,
                threshold,
                intervals,
                _,
            ) = analyze_recording(soil_content, freq)

            raw_ax = raw_axes[row, column]
            raw_ax.plot(t, q_pc)
            raw_ax.set_title(f"{freq} Hz input")
            raw_ax.set_ylabel("Amplitude (pC)")

            filtered_ax = filtered_axes[row, column]
            filtered_ax.plot(t, filtered, label="Filtered")
            filtered_ax.plot(t, envelope, alpha=0.7, label="Envelope")
            filtered_ax.plot(t, smoothed_envelope, label="Smoothed envelope")
            filtered_ax.axhline(
                y=threshold, color="r", linestyle="--", label="Threshold"
            )
            for start, end in intervals:
                filtered_ax.axvspan(t[start], t[end - 1], color="r", alpha=0.2)
            if len(intervals) > 1:
                filtered_ax.text(
                    0.5,
                    0.9,
                    "INVALID: multiple pulses",
                    transform=filtered_ax.transAxes,
                    ha="center",
                    color="red",
                )
            filtered_ax.set_title(f"{freq} Hz input")
            filtered_ax.set_ylabel("Amplitude (pC)")

            spectrogram_ax = spectrogram_axes[row, column]
            spectrogram_ax.specgram(q_pc, Fs=fs)
            spectrogram_ax.set_ylabel("Frequency (Hz)")
            spectrogram_ax.text(
                0.02,
                0.92,
                f"Input: {freq} Hz",
                transform=spectrogram_ax.transAxes,
                color="white",
            )

    for axes in (raw_axes, filtered_axes):
        for ax in axes[-1, :]:
            ax.set_xlabel("Time (s)")
    for ax in spectrogram_axes[-1, :]:
        ax.set_xlabel("Time (s)")

    fig_raw.suptitle("Signal before filtering")
    fig_filtered.suptitle("Filtered signal, envelope, and threshold")
    fig_spectrogram.suptitle("Signal spectrograms")
    handles, labels = filtered_axes[0, 0].get_legend_handles_labels()
    fig_filtered.legend(handles, labels, loc="upper center", ncol=4)
    fig_raw.tight_layout(rect=(0, 0, 1, 0.99))
    fig_filtered.tight_layout(rect=(0, 0, 1, 0.96))
    fig_spectrogram.tight_layout(rect=(0, 0, 1, 0.99))
    if save_figs:
        fig_raw.savefig(results_dir / "debug_raw_signals.png", dpi=300)
        fig_filtered.savefig(
            results_dir / "debug_filtered_envelopes_thresholds.png", dpi=300
        )
        fig_spectrogram.savefig(results_dir / "debug_spectrograms.png", dpi=300)
    plt.show()


def results(save_figs=False):
    medians_by_soil = {soil_content: [] for soil_content in soil_contents}
    no_pulse_frequencies = []
    for soil_content in soil_contents:
        for freq in freqs:
            pooled_median = analyze_recording(soil_content, freq)[-1]
            if pooled_median is None:
                medians_by_soil[soil_content].append(np.nan)
                no_pulse_frequencies.append(freq)
            else:
                medians_by_soil[soil_content].append(pooled_median)

    fig, ax = plt.subplots(figsize=(10, 6))
    for soil_content in soil_contents:
        ax.plot(
            freqs,
            medians_by_soil[soil_content],
            marker="o",
            label=soil_to_labels[soil_content],
        )
    if no_pulse_frequencies:
        ax.scatter(
            no_pulse_frequencies,
            np.zeros(len(no_pulse_frequencies)),
            marker="x",
            label="No pulses detected",
            zorder=3,
        )

    ax.set(
        ylabel="Pooled median pulse amplitude (pC)",
        title="Pulse amplitude versus frequency",
    )
    ax.set_ylim(bottom=0)
    ax.set_xlabel("Frequency (Hz)")
    ax.set_xticks(freqs)
    ax.tick_params(axis="x", labelrotation=50, labelsize=8)
    plt.setp(ax.get_xticklabels(), ha="right")
    ax.legend()
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    if save_figs:
        fig.savefig(results_dir / "pulse_amplitude_vs_frequency.png", dpi=300)
    plt.show()


              
if __name__ == "__main__":
    args = parse_args()
    if args.debug:
        debug(save_figs=args.save_figs)
    if args.results:
        results(save_figs=args.save_figs)