/*
 * Standard Device Information service (0x180A), read by the app to decide
 * whether a firmware update is needed:
 *
 *   Firmware Revision (0x2A26)  running image version, e.g. "1.3.0+0"
 *                               (the version the image was signed with)
 *   Model Number      (0x2A24)  board name, e.g. "adafruit_feather_nrf52840"
 *                               -- the app refuses a release built for a
 *                               different board
 *   Manufacturer Name (0x2A29)  "OpenGUT"
 *
 * Defined here rather than with CONFIG_BT_DIS because Zephyr's built-in DIS
 * takes the firmware version from a fixed Kconfig string, while this one
 * reports the version MCUboot actually booted. Do NOT also enable
 * CONFIG_BT_DIS, or there will be two Device Information services.
 *
 * Statically defined: no init call needed. Add this file to CMakeLists.txt.
 */

#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/devicetree.h>

#include "ota.h"
/* Board name for the OTA board check: the PCB version from the overlays
 * (zephyr,user { opengut-board = "..."; }), else the Zephyr board name. */
#if DT_NODE_HAS_PROP(DT_PATH(zephyr_user), opengut_board)
#define BOARD_ID DT_PROP(DT_PATH(zephyr_user), opengut_board)
#else
#define BOARD_ID CONFIG_BOARD
#endif


#define MANUFACTURER_NAME  "OpenGUT"

static ssize_t read_str(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                        void *buf, uint16_t len, uint16_t offset,
                        const char *value)
{
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value,
                             strlen(value));
}

static ssize_t read_fw_rev(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    return read_str(conn, attr, buf, len, offset, ota_version_string());
}

static ssize_t read_model(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                          void *buf, uint16_t len, uint16_t offset)
{
    return read_str(conn, attr, buf, len, offset, BOARD_ID);
}


static ssize_t read_manuf(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                          void *buf, uint16_t len, uint16_t offset)
{
    return read_str(conn, attr, buf, len, offset, MANUFACTURER_NAME);
}

BT_GATT_SERVICE_DEFINE(device_info_svc,
    BT_GATT_PRIMARY_SERVICE(BT_UUID_DIS),
    BT_GATT_CHARACTERISTIC(BT_UUID_DIS_FIRMWARE_REVISION, BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ, read_fw_rev, NULL, NULL),
    BT_GATT_CHARACTERISTIC(BT_UUID_DIS_MODEL_NUMBER, BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ, read_model, NULL, NULL),
    BT_GATT_CHARACTERISTIC(BT_UUID_DIS_MANUFACTURER_NAME, BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ, read_manuf, NULL, NULL),
);
