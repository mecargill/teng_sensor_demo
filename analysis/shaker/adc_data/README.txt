
sampling rate 10ksps down from 20ksps, with a 127 tap windowed sinc with fc of 4400Hz


no_soil and 1cm_soil: cap was 1nF. freqs:f_array = [1 3 5 7 10 15 20 25 27 30 32 35 40 45 50 55 60 65 70 75 80 85 90 100 110 120 130 140 150 160 170 180 190 200 220 240 260 280 300 340 380 420 500];  



matlab
% Parameters
f_array = [1 3 5 7 10 15 20 25 27 30 32 35 40 45 50 55 60 65 70 75 80 85 90 100 110 120 130 140 150 160 170 180 190 200 220 240 260 280 300 340 380 420 500];          % Frequency (Hz)
%f_array = [55]
fs = 44100;       % Sampling frequency (Hz)
duration = 3;     % Duration (seconds)
amplitude = 1;  % Amplitude (0 to 1)

for f = f_array
    % Generate sine wave
    t = 0:1/fs:duration-1/fs;
    x = amplitude * sin(2*pi*f*t);
    
    % Play sound
    sound(x, fs);
    pause(duration + 1)
end