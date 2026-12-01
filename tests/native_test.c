#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "protocol.h"
#include "matcher.h"

static void check_matcher(void)
{
    sensing_matcher_t m = {0};
    sensing_event_t packet = {.kind = EVENT_PACKET, .rx_timestamp = 100, .captured_us = 1000};
    sensing_event_t csi = {.kind = EVENT_CSI, .rx_timestamp = 100, .captured_us = 1001,
                           .csi = {.rssi = -42}};
    sensing_event_t out;
    sensing_frame_t sample;
    assert(!sensing_match(&m, &packet, 1002, 100, &out, &sample));
    assert(!sensing_match(&m, &packet, 1002, 100, &out, &sample));
    assert(sensing_match(&m, &csi, 1002, 100, &out, &sample));
    assert(out.rx_timestamp == 100 && sample.rssi == -42);
    memset(&m, 0, sizeof(m));
    assert(!sensing_match(&m, &csi, 1002, 100, &out, &sample));
    assert(sensing_match(&m, &packet, 1002, 100, &out, &sample));
    /* Different radio timestamps must never be associated. */
    memset(&m, 0, sizeof(m));
    packet.rx_timestamp = 101;
    assert(!sensing_match(&m, &packet, 1002, 100, &out, &sample));
    assert(!sensing_match(&m, &csi, 1002, 100, &out, &sample));
    packet.rx_timestamp = 100;
    assert(sensing_match(&m, &packet, 1002, 100, &out, &sample));
    /* Expired and queued-too-long callbacks cannot complete a pair. */
    memset(&m, 0, sizeof(m));
    assert(!sensing_match(&m, &packet, 1002, 100, &out, &sample));
    csi.captured_us = 1200;
    assert(!sensing_match(&m, &csi, 1200, 100, &out, &sample));
    assert(!sensing_match(&m, &packet, 1200, 100, &out, &sample));
    /* Bounded overflow evicts the oldest entry, retaining recent matches. */
    memset(&m, 0, sizeof(m));
    for (unsigned i = 0; i <= MATCHER_SLOTS; ++i) {
        packet.rx_timestamp = i;
        packet.captured_us = 2000 + i;
        assert(!sensing_match(&m, &packet, 2000 + i, 100, &out, &sample));
    }
    csi.rx_timestamp = MATCHER_SLOTS;
    csi.captured_us = 2050;
    assert(sensing_match(&m, &csi, 2050, 100, &out, &sample));
    csi.rx_timestamp = 0;
    assert(!sensing_match(&m, &csi, 2050, 100, &out, &sample));
    /* A wrapped 32-bit radio timestamp is just an opaque join key. */
    memset(&m, 0, sizeof(m));
    packet.rx_timestamp = csi.rx_timestamp = 0;
    packet.captured_us = csi.captured_us = 0x100000001ULL;
    assert(!sensing_match(&m, &csi, csi.captured_us, 100, &out, &sample));
    assert(sensing_match(&m, &packet, packet.captured_us, 100, &out, &sample));
    /* Two radios may produce the same timestamp; never cross their CSI. */
    memset(&m, 0, sizeof(m));
    packet.source_mac[5] = 1;
    csi.source_mac[5] = 2;
    assert(!sensing_match(&m, &packet, packet.captured_us, 100, &out, &sample));
    assert(!sensing_match(&m, &csi, csi.captured_us, 100, &out, &sample));
    csi.source_mac[5] = 1;
    assert(sensing_match(&m, &csi, csi.captured_us, 100, &out, &sample));
}

int main(int argc, char **argv)
{
    uint8_t bytes[SENSING_MAX_FRAME];
    sensing_frame_t frame = {0};
    if (argc == 2 && strcmp(argv[1], "roundtrip") == 0) {
        size_t n = fread(bytes, 1, sizeof(bytes), stdin);
        if (!sensing_decode(bytes, n, &frame)) return 2;
        n = sensing_encode(&frame, bytes, sizeof(bytes));
        return fwrite(bytes, 1, n, stdout) == n ? 0 : 3;
    }
    assert(sensing_crc16((const uint8_t *)"123456789", 9) == 0x29b1);
    frame = (sensing_frame_t){.type = SENSING_CSI, .seq = 0x12345678, .rx_id = 2, .tx_id = 1,
                            .timestamp_us = 0x0102030405060708ULL, .rssi = -73, .channel = 6,
                            .first_word_invalid = 1, .csi_len = 4, .csi = {-128, 127, -1, 0},
                            .system_id = SENSING_DEFAULT_SYSTEM, .session_id = 1};
    size_t n = sensing_encode(&frame, bytes, sizeof(bytes));
    assert(n == 39);
    assert(!sensing_encode(&frame, bytes, n - 1));
    sensing_frame_t decoded;
    assert(sensing_decode(bytes, n, &decoded));
    assert(decoded.seq == frame.seq && decoded.timestamp_us == frame.timestamp_us);
    assert(decoded.rssi == -73 && memcmp(decoded.csi, frame.csi, 4) == 0);
    for (size_t i = 0; i < n; ++i) {
        bytes[i] ^= 0x80;
        assert(!sensing_decode(bytes, n, &decoded));
        bytes[i] ^= 0x80;
    }
    for (size_t i = 0; i < n; ++i) assert(!sensing_decode(bytes, i, &decoded));
    frame.csi_len = 129;
    assert(!sensing_encode(&frame, bytes, sizeof(bytes)));
    check_matcher();
    return fwrite(bytes, 1, n, stdout) == n ? 0 : 3;
}
