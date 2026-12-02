#include "collector.h"
#include <string.h>

bool sensing_observation(const uint8_t *h, size_t length, const uint8_t own_mac[6],
                         int8_t rssi, uint8_t channel, uint64_t now,
                         sensing_observation_t *out)
{
    if (!h || !out || !own_mac || length < 24 || (h[0] & 3) || (h[1] & 8) ||
        rssi >= 0 || rssi < -127 || channel < 1 || channel > 11) return false;
    unsigned type = (h[0] >> 2) & 3, subtype = h[0] >> 4;
    /* Probe requests (no DS flags), or data sent from a station to an AP. */
    if (!((type == 0 && subtype == 4 && !(h[1] & 3)) || (type == 2 && (h[1] & 3) == 1)))
        return false;
    const uint8_t *mac = h + 10;
    unsigned nonzero = 0;
    for (unsigned i = 0; i < 6; ++i) nonzero |= mac[i];
    if (!nonzero || (mac[0] & 1) || !memcmp(mac, own_mac, 6)) return false;
    memcpy(out->mac, mac, 6);
    out->rssi = rssi;
    out->channel = channel;
    out->captured_us = now;
    return true;
}

bool sensing_report_append(sensing_frame_t *f, const sensing_observation_t *s, uint64_t now)
{
    if (f->csi_len < 8 || f->csi_len + 10u > SENSING_MAX_CSI || now < s->captured_us ||
        now - s->captured_us > 2000000) return false;
    uint8_t *p = (uint8_t *)f->csi + f->csi_len;
    memcpy(p, s->mac, 6);
    p[6] = (uint8_t)s->rssi;
    p[7] = s->channel;
    unsigned age = (unsigned)((now - s->captured_us) / 1000);
    p[8] = (uint8_t)age;
    p[9] = (uint8_t)(age >> 8);
    f->csi_len += 10;
    return true;
}
