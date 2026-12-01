#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SENSING_MAGIC 0x5343u
#define SENSING_VERSION 1u
#define SENSING_REQUEST 1u
#define SENSING_CSI 2u
#define SENSING_MOTHER 1u
#define SENSING_SATELLITE 2u
#define SENSING_MAX_CSI 128u
#define SENSING_HEADER_LEN 25u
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
    int8_t csi[SENSING_MAX_CSI];
} sensing_frame_t;

uint16_t sensing_crc16(const uint8_t *data, size_t len);
size_t sensing_encode(const sensing_frame_t *frame, uint8_t *out, size_t capacity);
bool sensing_decode(const uint8_t *data, size_t len, sensing_frame_t *out);
