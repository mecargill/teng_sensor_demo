import serial
import csv
import struct
import time
import os
import threading
from datetime import datetime
from collections import deque
import matplotlib
matplotlib.use("QtAgg")
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation

#this listens on a serial port and writes data to CSV

serial_port = "COM6"
baud_rate = 921600

START_BYTES = b"\xAB\xAB"
END_BYTES = b"\xCD\xCD"

STREAM_IDLE_RESET_SECONDS = 10.0
PLOT_SAMPLE_COUNT = 4000
MAX_SAMPLE_COUNT = 128
SEQUENCE_MASK = 0xFFFFFFFF
SEQUENCE_HALF_RANGE = 0x80000000
SEQUENCE_REORDER_WINDOW = 16

output_directory = "adc_data"
os.makedirs(output_directory, exist_ok=True)

byte_count_recv = 0
packet_count = 0
total_sample_count = 0
dropped_packet_count = 0
ignored_sequence_packet_count = 0
reordered_packet_count = 0
plot_samples = deque(maxlen=PLOT_SAMPLE_COUNT)
state_lock = threading.Lock()
stop_event = threading.Event()
adc_buffer = bytearray()
sequence_state = {
    "highest": None,
    "received": set(),
    "missing": set(),
}
last_packet_time = None
recording_file = None
recording_writer = None
fs_ema = -1
fs_ema_coeff = 0.1
fs_window_start = -1
fs_window_samples = 0


def track_sequence_number(sequence_number):
    if sequence_state["highest"] is None:
        sequence_state["highest"] = sequence_number
        sequence_state["received"].add(sequence_number)
        return "accepted", 0

    highest = sequence_state["highest"]
    sequence_delta = (sequence_number - highest) & SEQUENCE_MASK

    if sequence_delta == 0:
        return "duplicate", 0

    if sequence_delta < SEQUENCE_HALF_RANGE:
        missing = sequence_state["missing"]
        expired = {
            missing_sequence
            for missing_sequence in missing
            if ((sequence_number - missing_sequence) & SEQUENCE_MASK)
            > SEQUENCE_REORDER_WINDOW
        }
        missing.difference_update(expired)
        gap_size = sequence_delta - 1
        confirmed_drops = len(expired) + max(0, gap_size - SEQUENCE_REORDER_WINDOW)
        first_pending_offset = max(1, sequence_delta - SEQUENCE_REORDER_WINDOW)
        for offset in range(first_pending_offset, sequence_delta):
            missing.add((highest + offset) & SEQUENCE_MASK)

        sequence_state["received"] = {
            received_sequence
            for received_sequence in sequence_state["received"]
            if ((sequence_number - received_sequence) & SEQUENCE_MASK)
            <= SEQUENCE_REORDER_WINDOW
        }
        sequence_state["received"].add(sequence_number)
        sequence_state["highest"] = sequence_number
        return "accepted", confirmed_drops

    age = (highest - sequence_number) & SEQUENCE_MASK
    if age > SEQUENCE_REORDER_WINDOW:
        return "late", 0
    if sequence_number in sequence_state["received"]:
        return "duplicate", 0

    sequence_state["received"].add(sequence_number)
    sequence_state["missing"].discard(sequence_number)
    return "reordered", 0


def reset_stream_state():
    global fs_ema, fs_window_start, fs_window_samples

    sequence_state["highest"] = None
    sequence_state["received"].clear()
    sequence_state["missing"].clear()
    fs_ema = -1
    fs_window_start = -1
    fs_window_samples = 0


def pending_sequence_gap_count():
    return len(sequence_state["missing"])


def record_packet_activity(packet_time):
    global last_packet_time

    if (
        last_packet_time is not None
        and packet_time - last_packet_time >= STREAM_IDLE_RESET_SECONDS
    ):
        reset_stream_state()
    last_packet_time = packet_time


def parse_packet(packet):
    """Return (samples, sequence number), or None if the packet is invalid."""
    if len(packet) < len(START_BYTES) + 4 + 2 + len(END_BYTES):
        return None
    if not packet.startswith(START_BYTES) or not packet.endswith(END_BYTES):
        return None

    sequence_number = struct.unpack_from("<I", packet, len(START_BYTES))[0]
    num_samples = struct.unpack_from("<H", packet, len(START_BYTES) + 4)[0]
    payload_start = len(START_BYTES) + 4 + 2
    payload_end = payload_start + num_samples * 2
    expected_length = payload_end + len(END_BYTES)

    if len(packet) != expected_length:
        return None

    samples = list(struct.unpack_from(f"<{num_samples}H", packet, payload_start))
    return samples, sequence_number


def start_recording():
    global recording_file, recording_writer

    with state_lock:
        if recording_file is not None:
            return recording_file.name

        output_file = os.path.join(
            output_directory,
            "adc_data_" + datetime.now().strftime("%Y-%m-%d_%H_%M_%S.csv"),
        )
        recording_file = open(output_file, "w", newline="")
        recording_writer = csv.writer(recording_file)
        return output_file


def stop_recording():
    global recording_file, recording_writer

    with state_lock:
        if recording_file is not None:
            recording_file.close()
            recording_file = None
            recording_writer = None


def update_sample_rate(packet_time, sample_count):
    global fs_ema, fs_window_start, fs_window_samples

    if fs_window_start < 0:
        fs_window_start = packet_time
    fs_window_samples += sample_count
    elapsed = packet_time - fs_window_start
    if elapsed >= 1.0:
        current_fs = fs_window_samples / elapsed
        if fs_ema > 0:
            fs_ema = fs_ema * (1 - fs_ema_coeff) + current_fs * fs_ema_coeff
        else:
            fs_ema = current_fs
        fs_window_start = packet_time
        fs_window_samples = 0


def receiver_loop(ser):
    global byte_count_recv, packet_count, total_sample_count
    global dropped_packet_count, ignored_sequence_packet_count, reordered_packet_count
    global last_packet_time

    first_packet_received = True
    try:
        while not stop_event.is_set():
            received = ser.read(ser.in_waiting or 1)
            if not received:
                continue
            byte_count_recv += len(received)
            adc_buffer.extend(received)

            while len(adc_buffer) >= len(START_BYTES):
                start_index = adc_buffer.find(START_BYTES)
                if start_index < 0:
                    if adc_buffer[-1] == START_BYTES[0]:
                        del adc_buffer[:-1]
                    else:
                        adc_buffer.clear()
                    break
                if start_index > 0:
                    del adc_buffer[:start_index]

                header_length = len(START_BYTES) + 4 + 2
                if len(adc_buffer) < header_length:
                    break

                num_samples = struct.unpack_from(
                    "<H", adc_buffer, len(START_BYTES) + 4
                )[0]
                if num_samples > MAX_SAMPLE_COUNT:
                    del adc_buffer[0]
                    continue

                packet_length = header_length + num_samples * 2 + len(END_BYTES)
                if len(adc_buffer) < packet_length:
                    break

                packet = bytes(adc_buffer[:packet_length])
                parsed_packet = parse_packet(packet)
                if parsed_packet is None:
                    del adc_buffer[0]
                    continue
                del adc_buffer[:packet_length]

                samples, sequence_number = parsed_packet
                packet_time = time.perf_counter()
                with state_lock:
                    record_packet_activity(packet_time)
                    sequence_status, newly_dropped = track_sequence_number(sequence_number)
                    if sequence_status in ("duplicate", "late"):
                        ignored_sequence_packet_count += 1
                    else:
                        dropped_packet_count += newly_dropped
                        if sequence_status == "reordered":
                            reordered_packet_count += 1
                        plot_samples.extend(samples)
                        packet_count += 1
                        total_sample_count += len(samples)
                        update_sample_rate(packet_time, len(samples))
                        if recording_writer is not None:
                            recording_writer.writerow(samples)
                            recording_file.flush()

                if sequence_status in ("duplicate", "late"):
                    continue
                if first_packet_received:
                    print("Data is successfully being transferred")
                    first_packet_received = False
    except serial.SerialException as error:
        print(f"UART read failed: {error}")
        stop_event.set()


def update_plot(_frame, line, axis, status_text):
    with state_lock:
        samples = list(plot_samples)
        packets = packet_count
        total_samples = total_sample_count
        dropped_packets = dropped_packet_count
        ignored_packets = ignored_sequence_packet_count
        reordered_packets = reordered_packet_count
        pending_packets = pending_sequence_gap_count()
        is_recording = recording_file is not None
        measured_fs = fs_ema

    if samples:
        first_x = total_samples - len(samples)
        line.set_data(range(first_x, total_samples), samples)
        axis.set_xlim(first_x, total_samples)

    status = "Recording" if is_recording else "Not recording"
    observed_packets = packets + dropped_packets
    drop_rate = 100 * dropped_packets / observed_packets if observed_packets else 0.0
    status_text.set_text(
        f"{status} | packets: {packets} | dropped: {dropped_packets} "
        f"({drop_rate:.2f}%) | pending: {pending_packets} "
        f"| reordered: {reordered_packets} | duplicate/late: {ignored_packets} "
        f"| samples: {total_samples} | fs (measured): {(measured_fs/1000):.2f} kHz"
    )
    return line, status_text


def on_key(event):
    if event.key == "r":
        output_file = start_recording()
        print(f"Recording started: {output_file}")
    elif event.key == "e":
        stop_recording()
        print("Recording stopped")
    elif event.key == "q":
        stop_event.set()
        plt.close(figure)


def on_close(_event):
    stop_event.set()


ser = None
receiver = None
try:
    ser = serial.Serial(serial_port, baud_rate, timeout=1)
    print("Connected to serial port (ctrl+c to exit)")

    figure, axis = plt.subplots()
    line, = axis.plot([], [], linewidth=1)
    status_text = figure.text(0.02, 0.02, "Not recording")
    axis.set_title("ESP32 ADC live data")
    axis.set_xlabel("Sample")
    axis.set_ylabel("ADC value")
    axis.set_ylim(0, 4095)
    axis.set_xlim(0, PLOT_SAMPLE_COUNT)
    axis.grid(False)
    figure.canvas.mpl_connect("key_press_event", on_key)
    figure.canvas.mpl_connect("close_event", on_close)
    animation = FuncAnimation(
        figure,
        update_plot,
        fargs=(line, axis, status_text),
        interval=50,
        cache_frame_data=False,
    )

    receiver = threading.Thread(target=receiver_loop, args=(ser,), daemon=True)
    receiver.start()
    print("Press r in the graph to start recording, e to end recording, or q to quit")
    plt.show()
except KeyboardInterrupt:
    print("Exiting")
finally:
    stop_event.set()
    if receiver is not None:
        receiver.join(timeout=2)
    if ser is not None:
        ser.close()
    stop_recording()
    print(
        f"Received {packet_count} packets, dropped {dropped_packet_count}, "
        f"{pending_sequence_gap_count()} sequence gaps still pending, "
        f"recovered {reordered_packet_count} reordered packets, "
        f"ignored {ignored_sequence_packet_count} duplicate/late packets, "
        f"{total_sample_count} samples"
    )
    if ser is not None:
        print(f"{byte_count_recv / 1024.0:.2f} KB received over UART")
        print("Connection closed")
