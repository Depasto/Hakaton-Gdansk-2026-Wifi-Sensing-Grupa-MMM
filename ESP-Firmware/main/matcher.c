#include "matcher.h"
#include <string.h>

bool sensing_match(sensing_matcher_t *m, const sensing_event_t *e,
                   uint64_t now_us, uint64_t timeout_us,
                   sensing_event_t *packet, sensing_frame_t *csi)
{
    if (now_us - e->captured_us >= timeout_us) return false;
    size_t target = MATCHER_SLOTS;
    for (size_t i = 0; i < MATCHER_SLOTS; ++i) {
        sensing_slot_t *s = &m->slots[i];
        if (s->used && now_us - s->event.captured_us >= timeout_us) s->used = false;
        if (!s->used) {
            if (target == MATCHER_SLOTS) target = i;
            continue;
        }
        if (s->event.rx_timestamp != e->rx_timestamp ||
            memcmp(s->event.source_mac, e->source_mac, 6)) continue;
        if (s->event.kind == e->kind) return false;
        *packet = e->kind == EVENT_PACKET ? *e : s->event;
        *csi = e->kind == EVENT_CSI ? e->csi : s->event.csi;
        s->used = false;
        return true;
    }
    if (target == MATCHER_SLOTS) {
        target = 0;
        for (size_t i = 1; i < MATCHER_SLOTS; ++i)
            if (m->slots[i].event.captured_us < m->slots[target].event.captured_us) target = i;
    }
    m->slots[target].used = true;
    m->slots[target].event = *e;
    return false;
}
