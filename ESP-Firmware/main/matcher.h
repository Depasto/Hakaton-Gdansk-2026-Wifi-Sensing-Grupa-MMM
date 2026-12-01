#pragma once
#include "protocol.h"

#define MATCHER_SLOTS 16
typedef enum { EVENT_PACKET, EVENT_CSI } sensing_event_kind_t;
typedef struct {
    sensing_event_kind_t kind;
    uint32_t rx_timestamp;
    uint64_t captured_us;
    uint8_t source_mac[6];
    size_t packet_len;
    uint8_t packet[SENSING_MAX_FRAME];
    sensing_frame_t csi;
} sensing_event_t;
typedef struct {
    bool used;
    sensing_event_t event;
} sensing_slot_t;
typedef struct { sensing_slot_t slots[MATCHER_SLOTS]; } sensing_matcher_t;

/* Call only from the worker. Match by source MAC AND local radio timestamp. */
bool sensing_match(sensing_matcher_t *matcher, const sensing_event_t *event,
                   uint64_t now_us, uint64_t timeout_us,
                   sensing_event_t *packet, sensing_frame_t *csi);
