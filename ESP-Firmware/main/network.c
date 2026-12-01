#include "network.h"
#include <string.h>

static bool unicast(const uint8_t mac[6])
{
    static const uint8_t zero[6];
    return !(mac[0] & 1) && memcmp(mac, zero, 6);
}

void sensing_registry_init(sensing_registry_t *r, unsigned capacity)
{
    memset(r, 0, sizeof(*r));
    r->capacity = capacity <= SENSING_MAX_SATELLITES ? capacity : SENSING_MAX_SATELLITES;
}

int sensing_registry_find(const sensing_registry_t *r, const uint8_t mac[6])
{
    for (unsigned i = 0; i < r->capacity; ++i)
        if (r->peers[i].used && !memcmp(r->peers[i].mac, mac, 6)) return (int)i;
    return -1;
}

int sensing_registry_offer(sensing_registry_t *r, const uint8_t mac[6], uint32_t nonce,
                           uint64_t now, bool *created)
{
    *created = false;
    if (!unicast(mac)) return -1;
    int slot = sensing_registry_find(r, mac);
    if (slot < 0) {
        for (unsigned i = 0; i < r->capacity; ++i) {
            if (!r->peers[i].used) { slot = (int)i; break; }
        }
        if (slot < 0) return -1;
        r->peers[slot].used = true;
        memcpy(r->peers[slot].mac, mac, 6);
        *created = true;
    }
    sensing_peer_t *p = &r->peers[slot];
    if (!p->pending || p->nonce != nonce) p->retry_us = now;
    p->nonce = nonce;
    p->pending = true;
    p->offered_us = now;
    return slot;
}

bool sensing_registry_ack(sensing_registry_t *r, unsigned slot, uint32_t nonce)
{
    if (slot >= r->capacity) return false;
    sensing_peer_t *p = &r->peers[slot];
    if (!p->used || !p->pending || p->nonce != nonce) return false;
    p->pending = false;
    p->online = true;
    p->misses = 0;
    return true;
}

bool sensing_registry_miss(sensing_registry_t *r, unsigned slot, unsigned limit)
{
    if (slot >= r->capacity || !r->peers[slot].online) return false;
    sensing_peer_t *p = &r->peers[slot];
    if (++p->misses < limit) return false;
    p->online = false;
    return true;
}

int sensing_registry_next(sensing_registry_t *r)
{
    for (unsigned count = 0; count < r->capacity; ++count) {
        unsigned slot = r->cursor;
        r->cursor = (r->cursor + 1) % r->capacity;
        if (r->peers[slot].online) return (int)slot;
    }
    return -1;
}

void sensing_registry_export(const sensing_registry_t *r, uint32_t system,
                             uint8_t out[SENSING_MAP_SIZE])
{
    memset(out, 0, SENSING_MAP_SIZE);
    sensing_set_u32(out, system);
    for (unsigned i = 0; i < SENSING_MAX_SATELLITES; ++i)
        if (r->peers[i].used) memcpy(out + 4 + 6 * i, r->peers[i].mac, 6);
}

bool sensing_registry_import(sensing_registry_t *r, uint32_t system,
                             const uint8_t *data, size_t len)
{
    if (len != SENSING_MAP_SIZE || sensing_get_u32(data) != system) return false;
    sensing_registry_t restored;
    sensing_registry_init(&restored, SENSING_MAX_SATELLITES);
    static const uint8_t zero[6];
    for (unsigned i = 0; i < SENSING_MAX_SATELLITES; ++i) {
        const uint8_t *mac = data + 4 + 6 * i;
        if (!memcmp(mac, zero, 6)) continue;
        if (!unicast(mac) || sensing_registry_find(&restored, mac) >= 0) return false;
        restored.peers[i].used = true;
        memcpy(restored.peers[i].mac, mac, 6);
    }
    restored.capacity = r->capacity;
    *r = restored; /* All entries start offline until a fresh handshake. */
    return true;
}

bool sensing_satellite_register(sensing_satellite_t *s, const sensing_frame_t *f,
                                const uint8_t mac[6], uint64_t now)
{
    if (f->type != SENSING_REGISTER || f->system_id != s->system || !f->session_id ||
        f->seq != s->nonce || f->tx_id != 1 || !sensing_satellite_id(f->rx_id) ||
        f->csi_len != 4 || !unicast(mac)) return false;
    uint32_t lease_ms = sensing_get_u32((const uint8_t *)f->csi);
    if (lease_ms < 1000 || lease_ms > 120000) return false;
    if (s->id && now < s->expires_us && memcmp(mac, s->mother_mac, 6)) return false;
    s->id = f->rx_id;
    s->session = f->session_id;
    memcpy(s->mother_mac, mac, 6);
    s->lease_us = (uint64_t)lease_ms * 1000;
    s->expires_us = now + s->lease_us;
    return true;
}

bool sensing_satellite_request(sensing_satellite_t *s, const sensing_frame_t *f,
                               const uint8_t mac[6], uint64_t now)
{
    if (!s->id || now >= s->expires_us || f->type != SENSING_REQUEST ||
        f->rx_id != s->id || f->tx_id != 1 || f->system_id != s->system ||
        f->session_id != s->session || memcmp(mac, s->mother_mac, 6)) return false;
    s->expires_us = now + s->lease_us;
    return true;
}
