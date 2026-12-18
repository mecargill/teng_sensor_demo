from matplotlib import pyplot as plt
import numpy as np
import os

fs = 10000
specgram = True

csv_paths = {
    #insert your csv paths here along with the plot name
    "adc_data/sawtooth_no_soil_60hz.csv":"baseline noise before env det",
    "adc_data/sin_no_soil_60hz.csv":"baseline noise before env det"
}



for csv_path in csv_paths.keys():
    with open(csv_path, 'r') as file:
        flat_data = file.read().replace('\n', ',')

    # Parse into a flat NumPy array
    arr = np.fromstring(flat_data, sep=',', dtype=int)
    x = range(len(arr))
    plt.figure()
    plt.plot(x, arr)
    plt.ylabel("ADC Output (~0-3V, 0-4096)")
    plt.ylim((0, 4096))
    plt.title(f"{csv_paths[csv_path]}")
    if specgram:
        plt.figure()
        plt.specgram(arr - np.mean(arr), Fs=fs)
plt.show()