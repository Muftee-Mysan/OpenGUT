# Firmware Button Based Selection

- Use this firmware if you want to select modes using the buttons on the PCB. 

## Project Structure

- `src/` - Application source files
- `boards/` - Board overlay files
- `prj.conf` - Zephyr project configuration
- `CMakeLists.txt` - Build configuration

## Quick Start

1. Configure your Zephyr/NCS environment.
2. Build the project from the workspace root:
   ```bash
   west build -b nrf52840dk/nrf52840 Firmware/Firmware_Button_based_selection --pristine
   ```
3. Build for V1.5 hardware:
   ```bash
   west build -b nrf52840dk/nrf52840 Firmware/Firmware_Button_based_selection --pristine -- -DDTC_OVERLAY_FILE=C:/OpenGUT/Firmware/Firmware_Button_based_selection/nrf52840dk_nrf52840_v1_5.overlay
   ```
4. Flash to the board:
   ```bash
   west flash
   ```

