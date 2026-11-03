from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from scipy.signal import butter, sosfiltfilt, stft


DATA_PATH = Path(__file__).resolve().parent / "adc_data" / "chirp2.csv"
RESULTS_DIR = Path(__file__).resolve().parent / "chirp_analysis_results"

FS = 2000
ADC_CAL_COUNTS = np.array([0, 1233.9, 1857.3, 2497, 4095])
ADC_CAL_VOLTS = np.array([0, 1.119, 1.645, 2.177, 3.292])

CHIRP_START_TIME_S = 2.0
CHIRP_START_FREQUENCY_HZ = 10.0
CHIRP_END_FREQUENCY_HZ = 500.0
CHIRP_DURATION_S = 30.0
CHIRP_END_TIME_S = 27.5

WINDOW_SECONDS = 0.5
WINDOW_OVERLAP = 0.5
SEARCH_HALF_WIDTH_HZ = 75.0
MEASUREMENT_FILTER_HALF_WIDTH_HZ = 12.0

MAINS_FREQUENCY_HZ = 60.0
MAINS_HARMONICS = np.arange(1, 9) * MAINS_FREQUENCY_HZ
MAINS_NOTCH_HALF_WIDTH_HZ = 2.0
MAINS_FLAG_HALF_WIDTH_HZ = (
    MEASUREMENT_FILTER_HALF_WIDTH_HZ + MAINS_NOTCH_HALF_WIDTH_HZ
)

MAX_FIT_RMS_ERROR_HZ = 15.0
MAX_FIT_SLOPE_ERROR_FRACTION = 0.2
MAX_EXPECTED_TRACK_DEVIATION_HZ = 25.0
TRACK_REFINEMENT_HALF_WIDTH_HZ = 12.0
LINE_REFINEMENT_ITERATIONS = 3


def load_signal_volts(path):
    adc = np.fromstring(path.read_text().replace("\n", ","), sep=",")
    if adc.size == 0 or not np.all(np.isfinite(adc)):
        raise ValueError(f"No valid ADC samples found in {path}")
    if np.any((adc < ADC_CAL_COUNTS[0]) | (adc > ADC_CAL_COUNTS[-1])):
        raise ValueError("ADC samples are outside the calibrated range.")

    return np.interp(adc, ADC_CAL_COUNTS, ADC_CAL_VOLTS)


def remove_mains_harmonics(signal):
    filtered = signal
    for frequency_hz in MAINS_HARMONICS:
        low_hz = frequency_hz - MAINS_NOTCH_HALF_WIDTH_HZ
        high_hz = frequency_hz + MAINS_NOTCH_HALF_WIDTH_HZ
        if high_hz < FS / 2:
            notch = butter(
                3, [low_hz, high_hz], btype="bandstop", fs=FS, output="sos"
            )
            filtered = sosfiltfilt(notch, filtered)
    return filtered


def expected_chirp_frequency(time_s):
    sweep_rate_hz_s = (
        CHIRP_END_FREQUENCY_HZ - CHIRP_START_FREQUENCY_HZ
    ) / CHIRP_DURATION_S
    return CHIRP_START_FREQUENCY_HZ + sweep_rate_hz_s * (
        time_s - CHIRP_START_TIME_S
    )


def find_window_frequencies(filtered_signal, time_s):
    samples_per_window = round(WINDOW_SECONDS * FS)
    overlap_samples = round(samples_per_window * WINDOW_OVERLAP)
    frequencies, window_times, stft_values = stft(
        filtered_signal,
        fs=FS,
        window="hann",
        nperseg=samples_per_window,
        noverlap=overlap_samples,
        boundary=None,
    )

    valid = (
        (window_times >= CHIRP_START_TIME_S + WINDOW_SECONDS / 2)
        & (window_times <= CHIRP_END_TIME_S - WINDOW_SECONDS / 2)
    )
    window_times = window_times[valid]
    stft_values = np.abs(stft_values[:, valid])

    found_frequencies = []
    for column, center_time_s in enumerate(window_times):
        expected_hz = expected_chirp_frequency(center_time_s)
        search_band = (
            (np.abs(frequencies - expected_hz) <= SEARCH_HALF_WIDTH_HZ)
            & (frequencies >= CHIRP_START_FREQUENCY_HZ)
        )
        if not np.any(search_band):
            found_frequencies.append(np.nan)
            continue
        local_index = np.argmax(stft_values[search_band, column])
        found_frequencies.append(frequencies[search_band][local_index])

    return window_times, np.asarray(found_frequencies), frequencies, stft_values


def initial_fit_mask(window_times, found_frequencies):
    expected_frequencies = expected_chirp_frequency(window_times)
    valid = np.isfinite(found_frequencies) & (
        np.abs(found_frequencies - expected_frequencies)
        <= MAX_EXPECTED_TRACK_DEVIATION_HZ
    )
    expected_step_hz = (
        (CHIRP_END_FREQUENCY_HZ - CHIRP_START_FREQUENCY_HZ)
        / CHIRP_DURATION_S
        * np.median(np.diff(window_times))
    )
    track_start = None
    for start in range(max(0, valid.size - 3)):
        end = start + 4
        if not np.all(valid[start:end]):
            continue
        frequency_steps = np.diff(found_frequencies[start:end])
        if np.all(
            (frequency_steps > 0)
            & (frequency_steps <= expected_step_hz + 12.0)
        ):
            track_start = start
            break
    if track_start is None:
        raise ValueError(
            "Could not find four consecutive on-track, rising frequency windows."
        )
    valid[:track_start] = False
    return valid


def fit_frequency_line(window_times, found_frequencies, valid):
    if np.count_nonzero(valid) < 3:
        raise ValueError("Too few frequency points to fit the chirp line.")
    slope_hz_s, intercept_hz = np.polyfit(
        window_times[valid], found_frequencies[valid], 1
    )
    residuals_hz = (
        found_frequencies[valid]
        - (slope_hz_s * window_times[valid] + intercept_hz)
    )
    rms_error_hz = float(np.sqrt(np.mean(residuals_hz**2)))
    expected_slope_hz_s = (
        CHIRP_END_FREQUENCY_HZ - CHIRP_START_FREQUENCY_HZ
    ) / CHIRP_DURATION_S
    slope_error_fraction = abs(slope_hz_s - expected_slope_hz_s) / expected_slope_hz_s
    track_ok = (
        rms_error_hz <= MAX_FIT_RMS_ERROR_HZ
        and slope_error_fraction <= MAX_FIT_SLOPE_ERROR_FRACTION
    )
    return slope_hz_s, intercept_hz, rms_error_hz, track_ok


def select_peaks_near_line(
    window_times, stft_frequencies, stft_values, slope_hz_s, intercept_hz,
    start_index, half_width_hz,
):
    peak_frequencies = np.full(window_times.shape, np.nan)
    for index in range(start_index, window_times.size):
        line_frequency_hz = slope_hz_s * window_times[index] + intercept_hz
        candidates = np.flatnonzero(
            (np.abs(stft_frequencies - line_frequency_hz) <= half_width_hz)
            & (stft_frequencies >= CHIRP_START_FREQUENCY_HZ)
        )
        if candidates.size:
            peak_index = candidates[np.argmax(stft_values[candidates, index])]
            peak_frequencies[index] = stft_frequencies[peak_index]
    return peak_frequencies


def refine_frequency_line(
    window_times, initial_frequencies, stft_frequencies, stft_values
):
    initial_inliers = initial_fit_mask(window_times, initial_frequencies)
    first_index = int(np.flatnonzero(initial_inliers)[0])
    slope_hz_s, intercept_hz, _, _ = fit_frequency_line(
        window_times, initial_frequencies, initial_inliers
    )

    refined_points = initial_frequencies.copy()
    fit_mask = initial_inliers
    for _ in range(LINE_REFINEMENT_ITERATIONS):
        refined_points = select_peaks_near_line(
            window_times,
            stft_frequencies,
            stft_values,
            slope_hz_s,
            intercept_hz,
            first_index,
            TRACK_REFINEMENT_HALF_WIDTH_HZ,
        )
        fit_mask = np.isfinite(refined_points)
        slope_hz_s, intercept_hz, fit_rms_error_hz, track_ok = (
            fit_frequency_line(window_times, refined_points, fit_mask)
        )

    return (
        refined_points,
        fit_mask,
        slope_hz_s,
        intercept_hz,
        fit_rms_error_hz,
        track_ok,
        first_index,
    )


def measure_window_rms(filtered_signal, time_s, center_time_s):
    half_window = WINDOW_SECONDS / 2
    window = (time_s >= center_time_s - half_window) & (
        time_s < center_time_s + half_window
    )
    if not np.any(window):
        return np.nan
    return float(np.sqrt(np.mean(filtered_signal[window] ** 2)))


def main():
    RESULTS_DIR.mkdir(exist_ok=True)
    signal_v = load_signal_volts(DATA_PATH)
    signal_v -= np.mean(signal_v)
    time_s = np.arange(signal_v.size) / FS
    mains_filtered_signal_v = remove_mains_harmonics(signal_v)

    window_times, found_frequencies, stft_frequencies, stft_values = (
        find_window_frequencies(mains_filtered_signal_v, time_s)
    )
    _, raw_window_times, raw_stft_values = stft(
        signal_v,
        fs=FS,
        window="hann",
        nperseg=round(WINDOW_SECONDS * FS),
        noverlap=round(WINDOW_SECONDS * FS * WINDOW_OVERLAP),
        boundary=None,
    )
    raw_valid = (
        (raw_window_times >= CHIRP_START_TIME_S + WINDOW_SECONDS / 2)
        & (raw_window_times <= CHIRP_END_TIME_S - WINDOW_SECONDS / 2)
    )
    if not np.array_equal(raw_window_times[raw_valid], window_times):
        raise RuntimeError("Raw and filtered spectrogram windows do not align.")
    (
        fit_point_frequencies,
        fit_mask,
        fitted_slope_hz_s,
        fitted_intercept_hz,
        fit_rms_error_hz,
        track_ok,
        first_track_index,
    ) = refine_frequency_line(
        window_times,
        found_frequencies,
        stft_frequencies,
        stft_values,
    )
    line_frequencies = fitted_slope_hz_s * window_times + fitted_intercept_hz
    valid_measurements = fit_mask & (
        (line_frequencies >= CHIRP_START_FREQUENCY_HZ)
        & (line_frequencies <= CHIRP_END_FREQUENCY_HZ)
    )

    expected_slope_hz_s = (
        CHIRP_END_FREQUENCY_HZ - CHIRP_START_FREQUENCY_HZ
    ) / CHIRP_DURATION_S
    print(f"Expected chirp slope: {expected_slope_hz_s:.3f} Hz/s")
    print(f"Fitted peak-frequency slope: {fitted_slope_hz_s:.3f} Hz/s")
    print(f"Fitted line RMS residual: {fit_rms_error_hz:.2f} Hz")
    print(
        f"Used {np.count_nonzero(fit_mask)} STFT peaks to fit the refined line"
    )
    print(
        f"First coherent chirp window: "
        f"{window_times[first_track_index]:.2f} s"
    )
    print(f"Refined line passes configured check: {track_ok}")
    if not track_ok:
        print(
            "Warning: fitted line does not closely match the nominal chirp; "
            "inspect the spectrogram before interpreting amplitudes."
        )

    time_rows = []
    for index, (center_time_s, frequency_hz, is_valid) in enumerate(
        zip(window_times, line_frequencies, valid_measurements)
    ):
        if not is_valid:
            continue
        low_hz = max(1.0, frequency_hz - MEASUREMENT_FILTER_HALF_WIDTH_HZ)
        high_hz = min(FS / 2 - 1.0, frequency_hz + MEASUREMENT_FILTER_HALF_WIDTH_HZ)
        bandpass = butter(
            4, [low_hz, high_hz], btype="bandpass", fs=FS, output="sos"
        )
        bandpassed_signal = sosfiltfilt(bandpass, mains_filtered_signal_v)
        rms_v = measure_window_rms(
            bandpassed_signal, time_s, center_time_s
        )
        mains_distance_hz = float(
            np.min(np.abs(MAINS_HARMONICS - frequency_hz))
        )
        time_rows.append(
            (
                center_time_s,
                frequency_hz,
                fit_point_frequencies[index],
                expected_chirp_frequency(center_time_s),
                rms_v,
                mains_distance_hz <= MAINS_FLAG_HALF_WIDTH_HZ,
            )
        )

    results = np.array(
        time_rows,
        dtype=[
            ("time_s", float),
            ("line_frequency_hz", float),
            ("fit_peak_frequency_hz", float),
            ("expected_frequency_hz", float),
            ("voltage_rms_v", float),
            ("near_mains_harmonic", bool),
        ],
    )
    np.savetxt(
        RESULTS_DIR / "chirp2_amplitude_vs_frequency.csv",
        results,
        delimiter=",",
        header="time_s,line_frequency_hz,fit_peak_frequency_hz,expected_frequency_hz,voltage_rms_v,near_mains_harmonic",
        comments="",
        fmt=["%.4f", "%.2f", "%.2f", "%.2f", "%.8g", "%d"],
    )

    fig, axis = plt.subplots(figsize=(12, 6))
    axis.pcolormesh(
        window_times,
        stft_frequencies,
        20 * np.log10(
            np.abs(raw_stft_values[:, raw_valid]) + np.finfo(float).tiny
        ),
        shading="auto",
        cmap="viridis",
    )
    
    axis.set_ylim(0, 550)
    axis.set_xlabel("Time (s)")
    axis.set_ylabel("Frequency (Hz)")
    axis.set_title(
        "Original chirp2.csv spectrogram (unnotched) with fitted chirp lines"
    )
    axis.legend(loc="upper left")
    fig.colorbar(axis.collections[0], ax=axis, label="STFT magnitude (dB, V)")
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "chirp2_original_spectrogram.png", dpi=160)
    plt.close(fig)

    result_frequencies = results["line_frequency_hz"]
    result_rms = results["voltage_rms_v"]
    near_mains = results["near_mains_harmonic"]
    fig, axis = plt.subplots(figsize=(11, 6))
    axis.plot(result_frequencies, result_rms, color="0.75", linewidth=0.8)
    axis.scatter(
        result_frequencies[~near_mains],
        result_rms[~near_mains],
        color="tab:blue",
        s=24,
        label="RMS outside mains-harmonic bands",
    )
    axis.scatter(
        result_frequencies[near_mains],
        result_rms[near_mains],
        facecolors="none",
        edgecolors="tab:red",
        s=40,
        label="Near mains harmonic (notched; interpret cautiously)",
    )
    axis.set_xlabel("Refined line frequency (Hz)")
    axis.set_ylabel("Band-pass voltage RMS (V)")
    axis.set_title("chirp2.csv signal amplitude across frequency")
    axis.grid(True, alpha=0.3)
    axis.legend()
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "chirp2_amplitude_vs_frequency.png", dpi=160)
    plt.close(fig)

    strongest_candidates = results[~near_mains]
    strongest = strongest_candidates[
        np.argmax(strongest_candidates["voltage_rms_v"])
    ]
    print(
        f"Strongest unflagged window: {strongest['line_frequency_hz']:.1f} Hz, "
        f"{strongest['voltage_rms_v']:.4g} V RMS"
    )
    print(f"Saved results to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
