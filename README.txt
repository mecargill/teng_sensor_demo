OVERVIEW
-------------------------------
There is software that runs on an ESP32 to measure voltage and transmit it over wifi, and there is software that runs on a computer to read that information over wifi.

The ESP32 automatically runs its software when it has power.

You will need to run the computer's software via python.

The full software (esp32, computer, and some data analysis that I did) can be found here: https://github.com/mecargill/teng_sensor_demo)

STRUCTURE
-------------------------------
The top level folder contains python scripts and the requirements.txt containing the libraries they depend on. This is also where the folder adc_data should be. Udp reader is all that will be needed if doing it wirelessly - uart was for my initial testing before I got wifi to work.

env_det_demo (envelope detector demo) contains the ESP32 project, made using ESP IDF. Within that, main contains the source of the project. env_det_demo.c contains the main function. adc.c handles the adc initialization and sampling, adc_output handles the streaming of those samples to the laptop, either by uart (for initial wired prototyping) or udp (for the actual wireless demo). 

HOW TO UPDATE ESP32
---------------------------------
*Note: this is how to build and use with esp-idf.
You will need to download esp idf in order to build

To Flash (do once) from env_det_demo Run:
export.ps1
idf.py flash


HOW TO USE THE PYTHON PROGRAM
---------------------------------
To Use (do every time) (from top level folder):
1. double check 3.3V (3V3 on the ESP32) is connected to positive rail, GND to other positive rail (MAKE SURE THESE ARE CORRECT), VN is the pin used for ADC.
2. power esp32
3. connect to access point ESP32_ADC.
4. run ".venv/scripts/activate"
5. run "python udp_reader.py"
press r to record, e to end recording.

DATA INTERPRETATION
--------------------------------------------------------
for an estimate of charge: (num/4095) * 3.3 * capacitance.
a sample happens every 1/sample rate seconds.
