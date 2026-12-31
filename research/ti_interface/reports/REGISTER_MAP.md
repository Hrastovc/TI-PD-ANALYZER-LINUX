# HI Register Map

Recovered from `TitanUSB` constants and call sites.

| Addr | Name | Notes |
|---|---|---|
| 0x03 | HI_MODE_REG | |
| 0x05 | HI_UID_REG | |
| 0x08 | HI_CMD1_REG | 4CC command/status |
| 0x09 | HI_DATA1_REG | 4CC data |
| 0x0F | HI_VERSION_REG | 5-byte read, length-prefixed |
| 0x1E | HI_CMD_REG | alternate |
| 0x1F | HI_DATA_REG | alternate |
| 0x26 | HI_EXT_DATA_REG | |
| 0x2E | HI_BUILD_DESC_REG | |
| 0x2F | HI_BUILD_DEVICE_INFO_REG | |
| 0x30 | HI_RX_SRC_CAP_REG | |
| 0x33 | HI_TX_SNK_CAP_REG | |
| 0x35 | HI_ACTIVE_CONTRACT_REG | |
| 0x37 | HI_AUTO_NEG_SINK | |
| 0xF7 | HI_TITAN_MODE_REG | mode + debug/noise params |

Max HI read length enforced in wrapper messaging: 63 bytes.
