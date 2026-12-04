import csv
import os
import socket
import struct
import threading
import time
from collections import deque
from datetime import datetime

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation


UDP_BIND_ADDRESS = "0.0.0.0"
UDP_PORT = 6000
MAX_PACKET_SIZE = 2048
SOCKET_TIMEOUT_SECONDS = 1.0
STREAM_IDLE_RESET_SECONDS = 10.0
PLOT_SAMPLE_COUNT = 4000
SEQUENCE_MASK = 0xFFFFFFFF
SEQUENCE_HALF_RANGE = 0x80000000
SEQUENCE_REORDER_WINDOW = 16

START_BYTES = b"\xAB\xAB"
END_BYTES = b"\xCD\xCD"

output_directory = "adc_data"
os.makedirs(output_directory, exist_ok=True)

plot_samples = deque(maxlen=PLOT_SAMPLE_COUNT)
state_lock = threading.Lock()
stop_event = threading.Event()

recording_file = None
recording_writer = None
packet_count = 0
total_sample_count = 0
dropped_packet_count = 0
ignored_sequence_packet_count = 0
reordered_packet_count = 0
last_sender = None
sequence_state = {
    "highest": None,
    "received": set(),
    "missing": set(),
}


def track_sequence_number(sequence_number):
    if sequence_state["highest"] is None:
        sequence_state["highest"] = sequence_number
        sequence_state["received"].add(sequence_number)
        return "accepted", 0
    #calculate the difference from the current latest packet
    highest = sequence_state["highest"]
    sequence_delta = (sequence_number - highest) & SEQUENCE_MASK

    if sequence_delta == 0:
        return "duplicate", 0
    #if we're ahead (delta less than half range), this is the new latest packet (and it won't fill any in)
    if sequence_delta < SEQUENCE_HALF_RANGE:
        missing = sequence_state["missing"]
        #since this is new latest packet, it's not filling in any missing ones, so
        #  we clear out old missing sequences and admit they're really missing
        expired = {
            missing_sequence
            for missing_sequence in missing
            if ((sequence_number - missing_sequence) & SEQUENCE_MASK)
            > SEQUENCE_REORDER_WINDOW
        }
        missing.difference_update(expired)
        #normally, delta should be 1. the number in excess of 1 is the number missing
        gap_size = sequence_delta - 1

        #the confirmed drops is the number that have just expired
        #but, there is an edge case where the sequence number jumps by more than the reorder window,
        #  in which case we have to count the excess as confirmed drops. normally this will just 
        # be len(expired) though
        confirmed_drops = len(expired) + max(0, gap_size - SEQUENCE_REORDER_WINDOW)
        #if we have jumped more than 1, add to the missing
        #normally we add from 1 to sequence_delta - 1 (ie inclusive of gap size)
        #in that edge case, we only add the ones that are within the reorder window
        first_pending_offset = max(1, sequence_delta - SEQUENCE_REORDER_WINDOW)
        for offset in range(first_pending_offset, sequence_delta):
            missing.add((highest + offset) & SEQUENCE_MASK)
        #remove old recieved entries outside the window
        #we keep things that have a seq num diff <= window
        sequence_state["received"] = {
            received_sequence
            for received_sequence in sequence_state["received"]
            if ((sequence_number - received_sequence) & SEQUENCE_MASK)
            <= SEQUENCE_REORDER_WINDOW
        }
        sequence_state["received"].add(sequence_number)
        sequence_state["highest"] = sequence_number
        return "accepted", confirmed_drops
    #if we haven't returned by now, this is not the latest packet. 
    age = (highest - sequence_number) & SEQUENCE_MASK
    #if it's outside the window, it's late
    if age > SEQUENCE_REORDER_WINDOW:
        return "late", 0
    if sequence_number in sequence_state["received"]:
        return "duplicate", 0
    #otherwise, it's a received, and potentially eliminating a missing
    sequence_state["received"].add(sequence_number)
    sequence_state["missing"].discard(sequence_number)
    return "reordered", 0


def pending_sequence_gap_count():
    return len(sequence_state["missing"])


def reset_stream_state():
    global fs_ema, fs_window_start, fs_window_samples

    sequence_state["highest"] = None
    sequence_state["received"].clear()
    sequence_state["missing"].clear()
    fs_ema = -1
    fs_window_start = -1
    fs_window_samples = 0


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

fs_ema = -1
fs_ema_coeff = 0.1
fs_window_start = -1
fs_window_samples = 0
last_packet_time = None


def record_packet_activity(now):
    global last_packet_time

    if (
        last_packet_time is not None
        and now - last_packet_time >= STREAM_IDLE_RESET_SECONDS
    ):
        reset_stream_state()
    last_packet_time = now


def receiver_loop(sock):
    global packet_count, total_sample_count, dropped_packet_count, fs_ema
    global fs_window_start, fs_window_samples
    global ignored_sequence_packet_count, reordered_packet_count, last_sender

    while not stop_event.is_set():
        try:
            packet, sender = sock.recvfrom(MAX_PACKET_SIZE)
        except socket.timeout:
            continue
        except OSError:
            break

        parsed_packet = parse_packet(packet)
        if parsed_packet is None:
            print(f"Ignoring invalid packet of {len(packet)} bytes from {sender}")
            continue
        samples, sequence_number = parsed_packet

        with state_lock:
            cur_t = time.perf_counter()
            record_packet_activity(cur_t)

            sequence_status, newly_dropped = track_sequence_number(sequence_number)
            if sequence_status in ("duplicate", "late"):
                ignored_sequence_packet_count += 1
                continue

            dropped_packet_count += newly_dropped
            if sequence_status == "reordered":
                reordered_packet_count += 1
            plot_samples.extend(samples)
            packet_count += 1
            total_sample_count += len(samples)
            last_sender = sender

            if fs_window_start < 0:
                fs_window_start = cur_t
            fs_window_samples += len(samples)
            elapsed = cur_t - fs_window_start
            if elapsed >= 1.0:
                cur_fs = fs_window_samples / elapsed
                if fs_ema > 0:
                    fs_ema = fs_ema * (1 - fs_ema_coeff) + cur_fs * fs_ema_coeff
                else:
                    fs_ema = cur_fs
                fs_window_start = cur_t
                fs_window_samples = 0

            if recording_writer is not None:
                recording_writer.writerow(samples)
                recording_file.flush()


def update_plot(_frame, line, axis, status_text):
    with state_lock:
        samples = list(plot_samples)
        packets = packet_count
        total_samples = total_sample_count
        dropped_packets = dropped_packet_count
        ignored_packets = ignored_sequence_packet_count
        reordered_packets = reordered_packet_count
        pending_packets = pending_sequence_gap_count()
        sender = last_sender
        is_recording = recording_file is not None
        measured_fs = fs_ema

    if samples:
        first_x = total_samples - len(samples)
        line.set_data(range(first_x, total_samples), samples)
        axis.set_xlim(first_x, total_samples)

    status = "Recording" if is_recording else "Not recording"
    source = f" | source: {sender[0]}:{sender[1]}" if sender else ""
    observed_packets = packets + dropped_packets
    drop_rate = 100 * dropped_packets / observed_packets if observed_packets else 0.0
    status_text.set_text(
        f"{status} | packets: {packets} | dropped: {dropped_packets} "
        f"({drop_rate:.2f}%) | pending: {pending_packets} "
        f"| reordered: {reordered_packets} | duplicate/late: {ignored_packets} "
        f"| samples: {total_samples}{source}"
        f" | fs (measured): {(measured_fs/1000):.2f} kHz"
    )
    return line, status_text


sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.settimeout(SOCKET_TIMEOUT_SECONDS)
sock.bind((UDP_BIND_ADDRESS, UDP_PORT))

receiver = threading.Thread(target=receiver_loop, args=(sock,), daemon=True)
receiver.start()

figure, axis = plt.subplots()
line, = axis.plot([], [], linewidth=1)
status_text = figure.text(0.02, 0.02, "Not recording")
axis.set_title("ESP32 ADC live data")
axis.set_xlabel("Sample")
axis.set_ylabel("ADC value")
axis.set_ylim(0, 4095)
axis.set_xlim(0, PLOT_SAMPLE_COUNT)
axis.grid(False)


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


figure.canvas.mpl_connect("key_press_event", on_key)
figure.canvas.mpl_connect("close_event", on_close)
animation = FuncAnimation(
    figure,
    update_plot,
    fargs=(line, axis, status_text),
    interval=50,
    cache_frame_data=False,
)

print(f"Listening for UDP packets on {UDP_BIND_ADDRESS}:{UDP_PORT}")
print("Press r in the graph to start recording, e to end recording, or q to quit")

try:
    plt.show()
finally:
    stop_event.set()
    sock.close()
    receiver.join(timeout=2)
    stop_recording()
    print(
        f"Received {packet_count} packets, dropped {dropped_packet_count}, "
        f"{pending_sequence_gap_count()} sequence gaps still pending, "
        f"recovered {reordered_packet_count} reordered packets, "
        f"ignored {ignored_sequence_packet_count} duplicate/late packets, "
        f"{total_sample_count} samples"
    )
    print("Socket closed")
