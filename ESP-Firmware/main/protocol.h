#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SENSING_MAGIC 0x5343u
#define SENSING_VERSION 2u
#define SENSING_REQUEST 1u
#define SENSING_CSI 2u
#define SENSING_HELLO 3u
#define SENSING_REGISTER 4u
#define SENSING_ACK 5u
#define SENSING_ONLINE 6u
#define SENSING_OFFLINE 7u
#define SENSING_FULL 8u
#define SENSING_COLLECT_POLL 9u
#define SENSING_COLLECT_REPORT 10u
#define SENSING_COLLECT_ONLINE 11u
#define SENSING_COLLECT_OFFLINE 12u
#define SENSING_COLLECTOR 255u
#define SENSING_MOTHER 1u
#define SENSING_ROLE_SATELLITE 2u
#define SENSING_ROLE_COLLECTOR 3u
#define SENSING_DEFAULT_SYSTEM 0x4d4d4d01u
#define SENSING_MAX_CSI 128u
#define SENSING_HEADER_LEN 33u
#define SENSING_OVERHEAD (SENSING_HEADER_LEN + 2u)
#define SENSING_MAX_FRAME (SENSING_OVERHEAD + SENSING_MAX_CSI)

/* In-memory model only. Never transmit a C struct or depend on its padding. */
typedef struct {
    uint8_t type;
    uint32_t seq;
    uint8_t rx_id, tx_id;
    uint64_t timestamp_us;
    int8_t rssi;
    uint8_t channel, first_word_invalid;
    uint16_t csi_len;
    uint32_t system_id, session_id;
    int8_t csi[SENSING_MAX_CSI];
} sensing_frame_t;

bool sensing_satellite_id(uint8_t id);
void sensing_set_u32(uint8_t *out, uint32_t value);
uint32_t sensing_get_u32(const uint8_t *data);

uint16_t sensing_crc16(const uint8_t *data, size_t len);
size_t sensing_encode(const sensing_frame_t *frame, uint8_t *out, size_t capacity);
bool sensing_decode(const uint8_t *data, size_t len, sensing_frame_t *out);
