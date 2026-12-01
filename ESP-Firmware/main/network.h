#pragma once
#include "protocol.h"

#define SENSING_MAX_SATELLITES 16
#define SENSING_MAP_SIZE (4 + 6 * SENSING_MAX_SATELLITES)
typedef struct {
    uint8_t mac[6];
    bool used, online, pending;
    unsigned misses;
    uint32_t nonce;
    uint64_t offered_us, retry_us;
} sensing_peer_t;
typedef struct {
    sensing_peer_t peers[SENSING_MAX_SATELLITES];
    unsigned capacity, cursor;
} sensing_registry_t;

void sensing_registry_init(sensing_registry_t *r, unsigned capacity);
int sensing_registry_find(const sensing_registry_t *r, const uint8_t mac[6]);
int sensing_registry_offer(sensing_registry_t *r, const uint8_t mac[6], uint32_t nonce,
                           uint64_t now, bool *created);
bool sensing_registry_ack(sensing_registry_t *r, unsigned slot, uint32_t nonce);
bool sensing_registry_miss(sensing_registry_t *r, unsigned slot, unsigned limit);
int sensing_registry_next(sensing_registry_t *r);
void sensing_registry_export(const sensing_registry_t *r, uint32_t system,
                             uint8_t out[SENSING_MAP_SIZE]);
bool sensing_registry_import(sensing_registry_t *r, uint32_t system,
                             const uint8_t *data, size_t len);

typedef struct {
    uint8_t mother_mac[6], id;
    uint32_t nonce, session, system;
    uint64_t lease_us, expires_us;
} sensing_satellite_t;
bool sensing_satellite_register(sensing_satellite_t *s, const sensing_frame_t *f,
                                const uint8_t mac[6], uint64_t now);
bool sensing_satellite_request(sensing_satellite_t *s, const sensing_frame_t *f,
                               const uint8_t mac[6], uint64_t now);
