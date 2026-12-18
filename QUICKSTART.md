# TENG Sensor: Quick User Guide

This guide explains how to use the triboelectric nanogenerator (TENG) sensor to
see measurements on a computer.

## What you need

- The TENG sensor and its conditioning circuit
- An ESP32 board already flashed with this project's firmware
- A Windows computer
- The USB cable for the ESP32
- A Python environment with matplotlib, with an interactive backend
## 1. Double Check the hardware

Before turning on the system:

1. Make sure the circuit output is connected to the `VN` connection
   on the ESP32.
2. Make sure the ESP32 ground is connected to the circuit ground. (NOTE: both GND and 3V3 are on + labeled rails - the + rail nearest the capacitor is 3V3, other one is GND )
3. Supply the ESP32 with 3V3 on the + rail nearest the capacitor on the breadboard.


## 2. Start the ESP32

Connect power or the USB cable to the ESP32. The ESP32 automatically starts the
sensor firmware.

The ESP32 creates a Wi-Fi network:

```text
Network name: ESP32_ADC
Password: none
```

On the Windows computer, connect to `ESP32_ADC`.

## 3. Start the measurement program

Open a windows command line in the project folder, then run:

```powershell
.venv\Scripts\Activate.ps1
python udp_reader.py
```
Depending on whether you have a venv or what you have named it, the .venv\Scripts\Activate.ps1 may change.

A graph window should open. It shows the TENG sensor voltage data in real time.

If the graph does not receive data:

- Confirm that the computer is connected to `ESP32_ADC`.
- Allow Python through the Windows firewall if asked.
- Unplug and reconnect power to the ESP32.

## 4. Record a measurement

Click inside the graph window before pressing a key.

- Press `r` to start recording.
- Press `e` to stop recording.
- Press `q` to close the program.

Recorded files are saved in the `adc_data` folder. Each file name contains the
date and time, for example:

```text
adc_data_2026-12-18_11_20_22.csv
```

## 5. Understand the graph

The vertical axis shows the ESP32 ADC reading from 0 to 4095. This represents
the conditioned TENG signal voltage.

The status text near the bottom reports:

- Whether recording is active
- How many sensor packets arrived
- Whether any packets were dropped or received out of order
- How many samples arrived
- The estimated measurement sample rate

Packet loss usually indicates Wi-Fi interruption, but minor recording changes
are not unusual.

### Estimate charge

The graph stores relative 12-bit ADC values. To estimate the charge represented
by a point on the graph, multiply the estimated voltage by the capacitance in
the conditioning circuit:

```text
Voltage (V) = (ADC value / 4095) x 3.3 V

Charge (C) = Voltage (V) x Capacitance (F)
```

For example, if the signal circuit uses capacitance in picofarads, an equivalent
quick estimate is:

```text
Charge (pC) = [(ADC value / 4095) x 3.3] x Capacitance (pF)
```

This is an estimate because the ADC is not perfectly calibrated and the full
conditioning circuit can affect the measured value. Use the feedback or charge
reference capacitance shown in the circuit schematic or in the component
setup for `Capacitance`.

### Understand the time axis

The horizontal axis counts sample numbers. The time of a sample can be estimated
as:

```text
Time (seconds) = Sample number / fs
```

`fs` is the measured sample rate shown near the bottom of the plot. It is
currently 10 kHz in the normal firmware configuration, so 10,000 samples cover
approximately one second.

## 6. Plot a saved measurement

Open `plot_data.py` and change the `csv_paths` dictionary to include the saved
CSV file you want to view. For example:

```python
csv_paths = {
    "adc_data/adc_data_2026-12-18_11_20_22.csv": "TENG measurement"
}
```

Then run:

```powershell
python plot_data.py
```

Use `adc_data/archive/` for previously collected reference measurements.
Detailed firmware and software information is in [README.md](README.md).
