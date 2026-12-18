# ESP32 Triboelectric Sensor Demo

This repository contains firmware and host software for sampling an analog sensor,
filtering and transmitting the signal over Wi-Fi or USB, recording captures, and
analyzing those captures.

This system measures a triboelectric nanogenerator (TENG). A TENG produces small
electrical signals when its surfaces move, separate, or come into contact. The
ESP32 ADC samples the conditioned TENG signal, and the software displays and
records it on a computer.

The hardware combines an ESP32, TENG and conditioning circuitry, and a computer
running Python. The firmware targets the `esp32` IDF target in
`esp32_software/sdkconfig`.

## System overview

```text
Sensor/conditioning circuit
            |
            v
ESP32 ADC1 channel 3 (GPIO 39 / VN)
            |
            v
20 kSa/s continuous ADC
            |
            v
127-tap, 4.4 kHz low-pass FIR
            |
            v
2x decimation -> 10 kSa/s output
            |
      +-----+-----+
      |           |
 UDP / Wi-Fi   USB UART
      |           |
      +-----+-----+
            |
      Python live viewer
            |
      adc_data/*.csv
```

The ESP32 is currently configured to run the UDP version:

- Wi-Fi mode: open access point
- SSID: `ESP32_ADC`
- UDP destination: `192.168.4.2`
- UDP port: `6000`
- ADC input: ADC1 channel 3 (`GPIO39`, labeled `VN` on many ESP32 boards)
- ADC resolution: 12-bit, range approximately 0-4095
- Raw ADC sample rate: 20 kSa/s
- FIR decimation: 2
- Live output sample rate: 10 kSa/s

The firmware also contains a UART implementation for wired development.

## Repository layout

| Path | Purpose |
| --- | --- |
| `esp32_software/` | ESP-IDF firmware project |
| `esp32_software/main/env_det_demo.c` | Firmware entry point |
| `esp32_software/main/adc.c` | Continuous ADC, FIR filtering, decimation, packet framing |
| `esp32_software/main/adc_output.c` | UDP access-point and UART output implementations |
| `esp32_software/main/generate_fir.py` | Generates the FIR taps used at build time |
| `udp_reader.py` | UDP live plot, recording, and packet-loss status |
| `uart_reader.py` | Equivalent live reader for USB/UART |
| `plot_data.py` | Simple waveform and spectrogram plotting for selected CSV files |
| `adc_data/` | Captures produced by the readers |
| `analysis/` | Experiment-specific calibration and sensor-analysis scripts |
| `schematic/`, `sensor_pcb/` | KiCad schematic and PCB design |


## Hardware connection

Before applying power, verify the conditioning circuit and supply connections:

1. Connect the sensor output to ADC1 channel 3, `VN`/`GPIO39`.
2. Supply the ESP32 from a regulated 3.3 V source.
3. Verify that the sensor output stays within the ESP32 ADC input range.

The ADC is configured with 12 dB attenuation. Converting with 3.3V is JUST AN ESTIMATE, the ADC and the charge amplifier MUST BE CALIBRATED in order to quote exact measurements.

> [!WARNING]
> Do not connect higher-voltage sensor circuitry directly to `VN`/`GPIO39`.
> The ESP32 ADC input is not 5 V tolerant. Verify grounds and supply polarity
> before power is applied.

## Flash the ESP32

Install Espressif ESP-IDF 5.x and open an ESP-IDF-enabled terminal.

```powershell
cd esp32_software
idf.py set-target esp32
idf.py build
idf.py -p COM5 flash monitor
```

Replace `COM5` with the ESP32 serial port reported by Windows Device Manager.
Use `idf.py -p COM5 monitor` to view serial output after flashing.

The project generates `fir_taps.h` automatically during the build. Its defaults
are defined in `esp32_software/main/CMakeLists.txt`:

| CMake setting | Default | Meaning |
| --- | ---: | --- |
| `ADC_SAMPLE_RATE_HZ` | 20000 | Raw continuous-ADC sample rate |
| `ADC_DECIMATION` | 2 | Output decimation factor |
| `ADC_FIR_CUTOFF_HZ` | 4400 | FIR low-pass cutoff |
| `ADC_FIR_TAP_COUNT` | 127 | Odd 127-tap symmetric FIR |

You can change the signal-chain values in `main/CMakeLists.txt`, then rebuild.
Keep `ADC_FIR_CUTOFF_HZ` below the decimated signal's Nyquist frequency:
`ADC_SAMPLE_RATE_HZ / (2 * ADC_DECIMATION)`.

## Collect data over Wi-Fi

1. Power the ESP32.
2. Connect the computer to the `ESP32_ADC` Wi-Fi access point.
3. Confirm that the computer receives an address in the `192.168.4.x` network.
4. Create a Python virtual environment and install dependencies:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
```

5. Start the UDP receiver from the repository root:

```powershell
py udp_reader.py
```

The plot window listens on UDP port `6000`. Its status line reports packet count,
confirmed dropped packets, reordered packets, duplicate/late packets, sample
count, measured sample rate, and the ESP32 source address.

In the plot window:

- Press `r` to begin recording.
- Press `e` to stop recording.
- Press `q` or close the window to quit.

Recordings are written as flat CSV files in `adc_data/` using this name format:

```text
adc_data_YYYY-MM-DD_HH_MM_SS.csv
```

There is no timestamp or header column in the CSV file. Each row is a flat sequence
of 12-bit ADC values captured from the ESP32.

## Collect data over USB/UART

The firmware can instead transmit framed packets over UART by changing
`ADC_OUTPUT_MODE` in `esp32_software/main/adc.h`:

```c
#define ADC_OUTPUT_MODE ADC_OUTPUT_UART
```

Then rebuild and flash the firmware. Set the correct Windows serial port in
`uart_reader.py`:

```python
serial_port = "COM6"
baud_rate = 921600
```

Run the wired reader:

```powershell
py uart_reader.py
```

It uses the same packet framing and recording controls as `udp_reader.py`.

## Packet format

Both UART and UDP transmit little-endian, sequence-numbered packets:

```text
AB AB             2-byte start marker
sequence uint32   4-byte packet sequence number
count uint16      number of 16-bit ADC samples
sample[] uint16   ADC values
CD CD             2-byte end marker
```

The maximum host packet size is 2048 bytes, and the firmware batches at most
128 samples per packet. The host readers detect duplicates, late packets,
sequence gaps, and reordered packets.

## Plot and analyze captures

Edit `csv_paths` in `plot_data.py` to select files for a quick waveform and
spectrogram view. The current script passes `Fs=2000` to Matplotlib, but the
unmodified firmware path produces 10 kSa/s after decimation; update `Fs` in
`plot_data.py` to match the signal configuration and capture you are analyzing.

The `analysis/` subfolders contain experiment-specific scripts and data layouts:

- `calibration_30pF/`: calibration with a 30 pF reference
- `chirp_in_soil/`: frequency-sweep/chirp response
- `discrete_freqs_in_soil_vs_none/`: soil versus no-soil frequency comparisons
- `shaker/`: motion/shaker measurements
- `shaker_up_to_10cm/`: distance-dependent shaker measurements
- `soil_vs_none/`: comparison between soil and air/no-soil conditions

Each analysis script may expect capture names or relative data folders that differ
from the current `adc_data/` layout. Inspect the script's `DATA_DIR` and command-line
arguments before running it.

## Troubleshooting

**The Wi-Fi receiver sees no packets**

- Confirm the computer is joined to `ESP32_ADC`, not a phone hotspot or a
  different network.
- Allow Python through the Windows firewall for local UDP traffic.
- Verify the ESP32 destination address remains `192.168.4.2` and the port remains
  `6000`.
- Power-cycle or reflash the ESP32 if it did not start in access-point mode.

**The UART reader sees no data**

- Confirm `ADC_OUTPUT_MODE` is `ADC_OUTPUT_UART`.
- Update `serial_port` in `uart_reader.py`.
- Confirm the baud rate is `921600` and no serial monitor has the port open.

**ADC values are stuck or noisy**

- Verify the sensor connection is on `VN`/`GPIO39`.
- Check sensor, envelope-detector, and ADC ground continuity.
- Verify the 3.3 V rail and reject any reversed or floating supply connection.
- Plot a short baseline capture and compare it with existing files in
  `adc_data/archive/`.
