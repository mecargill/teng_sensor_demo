% Parameters
f = 3000;          % Frequency (Hz)
fs = 44100;       % Sampling frequency (Hz)
duration = 2;     % Duration (seconds)
amplitude = 0.5;  % Amplitude (0 to 1)

% Generate sine wave
t = 0:1/fs:duration-1/fs;
x = amplitude * sin(2*pi*f*t);

% Play sound
sound(x, fs);


this script was used with f varied.
duration should be 2.
The script was played once per capture.
sampling freq was 10ksps, down from 20ksps with 127 tap hamming windowed sinc with cutoff at 4400 Hz.