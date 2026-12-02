#include "protocol.h"
#include <string.h>

static void put_le(uint8_t *p, uint64_t value, size_t count)
{
    for (size_t i = 0; i < count; ++i) p[i] = (uint8_t)(value >> (8 * i));
}

static uint64_t get_le(const uint8_t *p, size_t count)
{
    uint64_t value = 0;
    for (size_t i = 0; i < count; ++i) value |= (uint64_t)p[i] << (8 * i);
    return value;
}

uint16_t sensing_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xffff;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}

void sensing_set_u32(uint8_t *out, uint32_t value) { put_le(out, value, 4); }
uint32_t sensing_get_u32(const uint8_t *data) { return (uint32_t)get_le(data, 4); }
bool sensing_satellite_id(uint8_t id) { return id >= 2 && id <= 254; }

static bool valid(const sensing_frame_t *f)
{
    if (f->channel < 1 || f->channel > 11 || f->first_word_invalid > 1) return false;
    if (!f->system_id || f->csi_len > SENSING_MAX_CSI) return false;
    if (f->type == SENSING_HELLO)
        return f->rx_id == 1 && f->tx_id == 0 && f->session_id == 0 &&
               !f->first_word_invalid && f->csi_len == 1 &&
               (f->csi[0] == SENSING_ROLE_SATELLITE || f->csi[0] == SENSING_ROLE_COLLECTOR);
    if (!f->session_id) return false;
    if (f->type != SENSING_CSI && f->first_word_invalid) return false;
    switch (f->type) {
    case SENSING_COLLECT_POLL:
        return f->rx_id == SENSING_COLLECTOR && f->tx_id == 1 && f->csi_len == 4 &&
               sensing_get_u32((const uint8_t *)f->csi) != 0;
    case SENSING_COLLECT_REPORT:
        if (f->rx_id != 1 || f->tx_id != SENSING_COLLECTOR || f->csi_len < 8 ||
            (f->csi_len - 8) % 10 || !sensing_get_u32((const uint8_t *)f->csi)) return false;
        for (unsigned i = 8; i < f->csi_len; i += 10) {
            const uint8_t *p = (const uint8_t *)f->csi + i;
            unsigned nonzero = 0;
            for (unsigned j = 0; j < 6; ++j) nonzero |= p[j];
            if (!nonzero || (p[0] & 1) || (int8_t)p[6] >= 0 || (int8_t)p[6] < -127 ||
                p[7] != f->channel || get_le(p + 8, 2) > 2000) return false;
        }
        return true;
    case SENSING_COLLECT_ONLINE:
    case SENSING_COLLECT_OFFLINE:
        return f->rx_id == 0 && f->tx_id == SENSING_COLLECTOR && f->csi_len == 6;
    case SENSING_REQUEST:
        return sensing_satellite_id(f->rx_id) && f->tx_id == 1 && f->csi_len == 0;
    case SENSING_REGISTER:
        return sensing_satellite_id(f->rx_id) && f->tx_id == 1 && f->csi_len == 4 &&
               sensing_get_u32((const uint8_t *)f->csi) >= 1000 &&
               sensing_get_u32((const uint8_t *)f->csi) <= 120000;
    case SENSING_ACK:
        return f->rx_id == 1 && sensing_satellite_id(f->tx_id) && f->csi_len == 0;
    case SENSING_ONLINE:
    case SENSING_OFFLINE:
        return f->rx_id == 0 && sensing_satellite_id(f->tx_id) && f->csi_len == 6;
    case SENSING_FULL:
        return f->rx_id == 0 && f->tx_id == 0 && f->csi_len == 6;
    case SENSING_CSI:
        return ((f->rx_id == 1 && sensing_satellite_id(f->tx_id)) ||
                (sensing_satellite_id(f->rx_id) && f->tx_id == 1)) &&
               f->csi_len >= 4 && f->csi_len % 2 == 0;
    default:
        return false;
    }
}

size_t sensing_encode(const sensing_frame_t *f, uint8_t *out, size_t capacity)
{
    if (!f || !out || !valid(f)) return 0;
    size_t len = SENSING_OVERHEAD + f->csi_len;
    if (capacity < len) return 0;
    put_le(out, SENSING_MAGIC, 2);
    out[2] = SENSING_VERSION;
    out[3] = f->type;
    put_le(out + 4, len, 2);
    put_le(out + 6, f->seq, 4);
    out[10] = f->rx_id;
    out[11] = f->tx_id;
    put_le(out + 12, f->timestamp_us, 8);
    out[20] = (uint8_t)f->rssi;
    out[21] = f->channel;
    out[22] = f->first_word_invalid;
    put_le(out + 23, f->csi_len, 2);
    put_le(out + 25, f->system_id, 4);
    put_le(out + 29, f->session_id, 4);
    memcpy(out + SENSING_HEADER_LEN, f->csi, f->csi_len);
    put_le(out + len - 2, sensing_crc16(out, len - 2), 2);
    return len;
}

bool sensing_decode(const uint8_t *data, size_t len, sensing_frame_t *out)
{
    if (!data || !out || len < SENSING_OVERHEAD || len > SENSING_MAX_FRAME) return false;
    if (get_le(data, 2) != SENSING_MAGIC || data[2] != SENSING_VERSION ||
        get_le(data + 4, 2) != len) return false;
    uint16_t csi_len = (uint16_t)get_le(data + 23, 2);
    if (csi_len > SENSING_MAX_CSI || len != SENSING_OVERHEAD + csi_len ||
        get_le(data + len - 2, 2) != sensing_crc16(data, len - 2)) return false;
    sensing_frame_t frame = {
        .type = data[3], .seq = (uint32_t)get_le(data + 6, 4),
        .rx_id = data[10], .tx_id = data[11],
        .timestamp_us = get_le(data + 12, 8), .rssi = (int8_t)data[20],
        .channel = data[21], .first_word_invalid = data[22], .csi_len = csi_len,
        .system_id = (uint32_t)get_le(data + 25, 4), .session_id = (uint32_t)get_le(data + 29, 4),
    };
    memcpy(frame.csi, data + SENSING_HEADER_LEN, csi_len);
    if (!valid(&frame)) return false;
    *out = frame;
    return true;
}
