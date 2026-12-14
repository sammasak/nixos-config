# 0095: ESP32 probe access on the host

## Context

naked-pi (role embedded) flashes and debugs ESP32 boards over USB for a headless SSH user. Firmware and flashing live
in the separate embedded-lab repo; the host only grants device access.

## Decision

modules/hardware/esp32-probes.nix adds the user to dialout and gives the CP210x, CH340/341/343 and FTDI serial
bridges and Espressif's native USB-Serial/JTAG (303a) to that group. Each tty rule sets `ID_MM_DEVICE_IGNORE`, so
ModemManager never AT-probes the adapter (which garbles flashing) whether or not a role masks ModemManager. Espressif's
raw usb node (303a:1001) is in dialout too, so probe-rs and JTAG work with no logind seat (no uaccess).

## Consequence

Any dialout member reaches the probes; espflash and probe-rs's udev rules are on the host.
