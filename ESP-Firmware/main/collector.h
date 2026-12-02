#pragma once
#include "protocol.h"

/* Only these metadata cross the Wi-Fi callback boundary. No packet contents. */
typedef struct {
    uint8_t mac[6];
    int8_t rssi;
    uint8_t channel;
    uint64_t captured_us;
} sensing_observation_t;

/* Accept probe requests and station-originated data; exclude APs, WDS,
 * control frames, ESP-NOW action frames, retransmissions and own transmissions. */
bool sensing_observation(const uint8_t *header, size_t length, const uint8_t own_mac[6],
                         int8_t rssi, uint8_t channel, uint64_t now,
                         sensing_observation_t *out);
/* Report prefix: boot nonce LE32, cumulative lost samples LE32.
 * Record: MAC[6], RSSI i8, channel u8, age_ms LE16 (relative to report time). */
bool sensing_report_append(sensing_frame_t *frame, const sensing_observation_t *sample, uint64_t now);
