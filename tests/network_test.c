#include <assert.h>
#include <string.h>
#include "network.h"

static sensing_frame_t wire(const sensing_frame_t *frame)
{
    uint8_t bytes[SENSING_MAX_FRAME];
    sensing_frame_t result;
    size_t n = sensing_encode(frame, bytes, sizeof(bytes));
    assert(n && sensing_decode(bytes, n, &result));
    return result;
}

int main(void)
{
    const uint8_t mac[3][6] = {{0x24, 1, 2, 3, 4, 5}, {0x24, 1, 2, 3, 4, 6}, {0x24, 1, 2, 3, 4, 7}};
    const uint8_t mother[6] = {0x24, 9, 8, 7, 6, 5};
    sensing_registry_t registry;
    sensing_registry_init(&registry, 2);
    sensing_satellite_t sats[2];
    bool created;
    assert(sensing_registry_next(&registry) == -1);
    /* End-to-end registration through the real wire codec and state handlers. */
    for (unsigned i = 0; i < 2; ++i) {
        sats[i] = (sensing_satellite_t){.nonce = 100 + i, .system = SENSING_DEFAULT_SYSTEM};
        sensing_frame_t hello = {.type = SENSING_HELLO, .rx_id = 1, .seq = sats[i].nonce,
                                 .system_id = sats[i].system, .channel = 6, .csi_len = 1,
                                 .csi = {SENSING_ROLE_SATELLITE}};
        hello = wire(&hello);
        int slot = sensing_registry_offer(&registry, mac[i], hello.seq, 0, &created);
        assert(slot == (int)i && created);
        assert(!sensing_registry_ack(&registry, slot, hello.seq + 10));
        assert(sensing_registry_next(&registry) == -1 || i == 1);
        sensing_frame_t registration = {.type = SENSING_REGISTER, .rx_id = slot + 2, .tx_id = 1,
            .seq = hello.seq, .system_id = hello.system_id, .session_id = 42, .channel = 6, .csi_len = 4};
        sensing_set_u32((uint8_t *)registration.csi, 5000);
        registration = wire(&registration);
        assert(sensing_satellite_register(&sats[i], &registration, mother, 10));
        assert(sats[i].id == i + 2 && sats[i].session == 42);
        sensing_frame_t ack = {.type = SENSING_ACK, .rx_id = 1, .tx_id = sats[i].id,
            .seq = sats[i].nonce, .system_id = sats[i].system, .session_id = sats[i].session, .channel = 6};
        ack = wire(&ack);
        assert(sensing_registry_ack(&registry, slot, ack.seq));
        assert(!sensing_registry_ack(&registry, slot, ack.seq));
    }
    registry.cursor = 0;
    for (unsigned i = 0; i < 20; ++i) {
        int slot = sensing_registry_next(&registry);
        assert(slot == (int)(i % 2));
        sensing_frame_t request = {.type = SENSING_REQUEST, .rx_id = slot + 2, .tx_id = 1,
            .seq = i, .system_id = SENSING_DEFAULT_SYSTEM, .session_id = 42, .channel = 6};
        request = wire(&request);
        assert(sensing_satellite_request(&sats[slot], &request, mother, 1000 + i));
        assert(!sensing_satellite_request(&sats[1 - slot], &request, mother, 1000 + i));
        request.session_id = 41;
        assert(!sensing_satellite_request(&sats[slot], &request, mother, 1000 + i));
        request.session_id = 42;
        request.system_id++;
        assert(!sensing_satellite_request(&sats[slot], &request, mother, 1000 + i));
        request.system_id--;
        assert(!sensing_satellite_request(&sats[slot], &request, mac[0], 1000 + i));
        assert(!sensing_satellite_request(&sats[slot], &request, mother, 6000000));
    }
    assert(sensing_registry_offer(&registry, mac[2], 200, 2000, &created) == -1 && !created);
    for (unsigned i = 0; i < 4; ++i) assert(!sensing_registry_miss(&registry, 0, 5));
    assert(sensing_registry_miss(&registry, 0, 5));
    assert(!sensing_registry_miss(&registry, 0, 5));
    for (unsigned i = 0; i < 5; ++i) assert(sensing_registry_next(&registry) == 1);
    /* Reconnection retains ID, rejects the ACK from an old boot, clears failures. */
    assert(sensing_registry_offer(&registry, mac[0], 555, 3000, &created) == 0 && !created);
    assert(!sensing_registry_ack(&registry, 0, 100));
    assert(sensing_registry_ack(&registry, 0, 555));
    assert(registry.peers[0].misses == 0);
    /* Persistence uses explicit bytes, validates duplicates and group, resets liveness. */
    uint8_t blob[SENSING_MAP_SIZE];
    sensing_registry_export(&registry, SENSING_DEFAULT_SYSTEM, blob);
    sensing_registry_t restored;
    sensing_registry_init(&restored, 2);
    assert(!sensing_registry_import(&restored, SENSING_DEFAULT_SYSTEM + 1, blob, sizeof(blob)));
    assert(!sensing_registry_import(&restored, SENSING_DEFAULT_SYSTEM, blob, sizeof(blob) - 1));
    assert(sensing_registry_import(&restored, SENSING_DEFAULT_SYSTEM, blob, sizeof(blob)));
    assert(sensing_registry_find(&restored, mac[0]) == 0);
    assert(sensing_registry_find(&restored, mac[1]) == 1);
    assert(sensing_registry_next(&restored) == -1);
    memcpy(blob + 10, blob + 4, 6);
    assert(!sensing_registry_import(&restored, SENSING_DEFAULT_SYSTEM, blob, sizeof(blob)));
    assert(sensing_registry_find(&restored, mac[1]) == 1); /* Failed import is atomic. */
    /* A foreign/stale registration cannot steal a live satellite. */
    sensing_frame_t registration = {.type = SENSING_REGISTER, .rx_id = 2, .tx_id = 1,
        .seq = sats[0].nonce, .system_id = SENSING_DEFAULT_SYSTEM, .session_id = 43,
        .channel = 6, .csi_len = 4};
    sensing_set_u32((uint8_t *)registration.csi, 5000);
    assert(!sensing_satellite_register(&sats[0], &registration, mac[2], 3000));
    registration.seq++;
    assert(!sensing_satellite_register(&sats[0], &registration, mother, 3000));
    registration.seq--;
    registration.system_id++;
    assert(!sensing_satellite_register(&sats[0], &registration, mother, 3000));
    registration.system_id--;
    assert(sensing_satellite_register(&sats[0], &registration, mother, 3000));
    assert(sats[0].session == 43); /* Same mother after reboot is accepted. */
    return 0;
}
