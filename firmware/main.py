from machine import ADC, Pin
import bluetooth
import struct
import time
from micropython import const

# -----------------------
# ADC Setup
# -----------------------
adc1 = ADC(Pin(34))
adc2 = ADC(Pin(35))

for adc in (adc1, adc2):
    adc.atten(ADC.ATTN_11DB)
    adc.width(ADC.WIDTH_12BIT)

# -----------------------
# BLE Setup
# -----------------------
_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)

_FLAG_READ = const(0x0002)
_FLAG_NOTIFY = const(0x0010)

SERVICE_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef0")
CHAR_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef1")

SERVICE = (
    SERVICE_UUID,
    (
        (CHAR_UUID, _FLAG_READ | _FLAG_NOTIFY),
    ),
)

ble = bluetooth.BLE()
ble.active(True)

((char_handle,),) = ble.gatts_register_services((SERVICE,))

connections = set()


def advertising_payload(name):
    payload = bytearray()

    # Flags
    payload += bytes((2, 0x01, 0x06))

    # Device name
    name_bytes = name.encode()
    payload += bytes((len(name_bytes) + 1, 0x09)) + name_bytes

    return payload


def advertise():
    adv = advertising_payload("BPW34")
    ble.gap_advertise(100000, adv)


def irq(event, data):
    if event == _IRQ_CENTRAL_CONNECT:
        conn, _, _ = data
        connections.add(conn)
        print("BLE connected")

    elif event == _IRQ_CENTRAL_DISCONNECT:
        conn, _, _ = data
        connections.remove(conn)
        print("BLE disconnected")
        advertise()


ble.irq(irq)

advertise()

print("BLE advertising: BPW34")


# -----------------------
# Send voltage data
# -----------------------
# Packet layout: struct.pack("ff", v1, v2)
#   v1 = GPIO34 (adc1) = PD0 reflected  / bit-0 channel
#   v2 = GPIO35 (adc2) = PD1 transmitted / bit-1 channel
# Receiver must unpack as: pd0_reflected, pd1_transmitted = struct.unpack("ff", data)
while True:
    raw1 = adc1.read()
    raw2 = adc2.read()

    v1 = raw1 * 3.3 / 4095   # GPIO34 → PD0 reflected
    v2 = raw2 * 3.3 / 4095   # GPIO35 → PD1 transmitted

    # Send two floats: (PD0_reflected, PD1_transmitted)
    data = struct.pack("ff", v1, v2)

    ble.gatts_write(char_handle, data)

    for conn in connections:
        ble.gatts_notify(conn, char_handle, data)

    print("Voltage:", v1, v2)

    time.sleep(0.5)