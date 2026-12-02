#include <stdatomic.h>
#include <string.h>
#include "sdkconfig.h"
#include "driver/uart.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "matcher.h"
#include "network.h"
#include "collector.h"

#ifdef CONFIG_SENSING_ROLE_MOTHER
#define IS_MOTHER 1
#else
#define IS_MOTHER 0
#endif

#ifdef CONFIG_SENSING_ROLE_COLLECTOR
#define IS_COLLECTOR 1
#else
#define IS_COLLECTOR 0
#endif

/* One collector, outside the persistent satellite registry and CSI scheduler. */
static struct {
    uint8_t mac[6];
    bool used, online, awaiting;
    uint32_t nonce, poll_seq;
    uint64_t seen_us, deadline, next_poll;
} collector;
static QueueHandle_t samples;
static atomic_uint sample_drops;

static const uint8_t broadcast[6] = {255, 255, 255, 255, 255, 255};
typedef struct { unsigned count; sensing_frame_t frames[2]; } usb_message_t;
static QueueHandle_t events, usb_messages;
static SemaphoreHandle_t tx_available;
static uint8_t own_mac[6];
static sensing_matcher_t matcher;
static sensing_registry_t registry;
static sensing_satellite_t satellite;
static nvs_handle_t nvs;
static uint32_t mother_session, seq, active_seq;
static int active_slot = -1;
static uint64_t deadline, next_send, next_snapshot, next_hello, next_ack;
static unsigned register_cursor;
static bool ack_pending, have_last;
static uint32_t last_seq;
static uint64_t last_response;
/* Debugger counters; UART is exclusively binary. */
static struct {
    atomic_uint queue_drops, tx_failures;
    unsigned timeouts, invalid_packets, usb_drops, pairs, nvs_errors, peer_errors;
} stats;

static uint32_t nonce(void) { uint32_t n = esp_random(); return n ? n : 1; }

static sensing_frame_t frame_of(uint8_t type, uint8_t rx, uint8_t tx, uint32_t number)
{
    return (sensing_frame_t){
        .type = type, .rx_id = rx, .tx_id = tx, .seq = number,
        .channel = CONFIG_SENSING_CHANNEL, .system_id = CONFIG_SENSING_SYSTEM_ID,
        .session_id = IS_MOTHER ? mother_session : satellite.session,
    };
}

static void received(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (!info || !info->rx_ctrl || !data || len < SENSING_OVERHEAD || len > SENSING_MAX_FRAME ||
        data[0] != 0x43 || data[1] != 0x53 || data[2] != SENSING_VERSION) return;
    bool addressed = !memcmp(info->des_addr, own_mac, 6);
    bool discovery = data[3] == SENSING_HELLO && !memcmp(info->des_addr, broadcast, 6);
    if (!addressed && !discovery) return;
    sensing_event_t event = {
        .kind = EVENT_PACKET, .rx_timestamp = info->rx_ctrl->timestamp,
        .captured_us = esp_timer_get_time(), .packet_len = (size_t)len,
    };
    memcpy(event.source_mac, info->src_addr, 6);
    memcpy(event.packet, data, len);
    if (xQueueSend(events, &event, 0) != pdTRUE) atomic_fetch_add(&stats.queue_drops, 1);
}

static void got_csi(void *ctx, wifi_csi_info_t *info)
{
    (void)ctx;
    if (!info || !info->buf || info->len < 4 || info->len > SENSING_MAX_CSI ||
        info->len % 2 || memcmp(info->dmac, own_mac, 6)) return;
    sensing_event_t event = {
        .kind = EVENT_CSI, .rx_timestamp = info->rx_ctrl.timestamp,
        .captured_us = esp_timer_get_time(),
        .csi = {.type = SENSING_CSI, .rssi = info->rx_ctrl.rssi,
                .channel = info->rx_ctrl.channel, .first_word_invalid = info->first_word_invalid,
                .csi_len = info->len, .system_id = CONFIG_SENSING_SYSTEM_ID},
    };
    memcpy(event.source_mac, info->mac, 6);
    event.csi.timestamp_us = event.captured_us;
    memcpy(event.csi.csi, info->buf, info->len);
    if (xQueueSend(events, &event, 0) != pdTRUE) atomic_fetch_add(&stats.queue_drops, 1);
}

static void sniffed(void *buffer, wifi_promiscuous_pkt_type_t type)
{
    if (!buffer || (type != WIFI_PKT_MGMT && type != WIFI_PKT_DATA)) return;
    const wifi_promiscuous_pkt_t *packet = buffer;
    if (packet->rx_ctrl.rx_state || packet->rx_ctrl.channel != CONFIG_SENSING_CHANNEL) return;
    sensing_observation_t sample;
    uint64_t now = esp_timer_get_time();
    if (!sensing_observation(packet->payload, packet->rx_ctrl.sig_len, own_mac,
                             packet->rx_ctrl.rssi, packet->rx_ctrl.channel, now, &sample)) return;
    /* Callback-local bounded cache: at most one observation/MAC per 200 ms.
     * Wi-Fi invokes this callback serially. Only metadata enter the queue. */
    static sensing_observation_t recent[64];
    unsigned oldest = 0;
    for (unsigned i = 0; i < 64; ++i) {
        if (!memcmp(recent[i].mac, sample.mac, 6)) {
            if (now - recent[i].captured_us < 200000) return;
            oldest = i;
            break;
        }
        if (recent[i].captured_us < recent[oldest].captured_us) oldest = i;
    }
    recent[oldest] = sample;
    if (xQueueSend(samples, &sample, 0) != pdTRUE) atomic_fetch_add(&sample_drops, 1);
}

static void sent(const esp_now_send_info_t *info, esp_now_send_status_t status)
{
    (void)info;
    if (status != ESP_NOW_SEND_SUCCESS) atomic_fetch_add(&stats.tx_failures, 1);
    xSemaphoreGive(tx_available);
}

static bool ensure_peer(const uint8_t mac[6])
{
    if (esp_now_is_peer_exist(mac)) return true;
    esp_now_peer_info_t peer = {.channel = CONFIG_SENSING_CHANNEL, .ifidx = WIFI_IF_STA};
    memcpy(peer.peer_addr, mac, 6);
    if (esp_now_add_peer(&peer) != ESP_OK) { ++stats.peer_errors; return false; }
    esp_now_rate_config_t rate = {.phymode = WIFI_PHY_MODE_HT20, .rate = WIFI_PHY_RATE_MCS0_LGI};
    if (esp_now_set_peer_rate_config(mac, &rate) != ESP_OK) {
        esp_now_del_peer(mac);
        ++stats.peer_errors;
        return false;
    }
    return true;
}

static bool send_frame(const uint8_t mac[6], const sensing_frame_t *frame)
{
    uint8_t bytes[SENSING_MAX_FRAME];
    size_t len = sensing_encode(frame, bytes, sizeof(bytes));
    if (!len || xSemaphoreTake(tx_available, 0) != pdTRUE) return false;
    if (esp_now_send(mac, bytes, len) != ESP_OK) {
        atomic_fetch_add(&stats.tx_failures, 1);
        xSemaphoreGive(tx_available);
        return false;
    }
    return true;
}

static void publish_status(uint8_t type, uint8_t id, const uint8_t mac[6], uint64_t now)
{
    usb_message_t message = {.count = 1};
    message.frames[0] = frame_of(type, 0, id, id == SENSING_COLLECTOR ? collector.nonce : (id >= 2 ? registry.peers[id - 2].nonce : 0));
    message.frames[0].timestamp_us = now;
    message.frames[0].csi_len = 6;
    memcpy(message.frames[0].csi, mac, 6);
    if (xQueueSend(usb_messages, &message, 0) != pdTRUE) ++stats.usb_drops;
}

static void usb_writer(void *arg)
{
    (void)arg;
    usb_message_t message;
    uint8_t bytes[2 * SENSING_MAX_FRAME];
    for (;;) {
        if (xQueueReceive(usb_messages, &message, portMAX_DELAY) != pdTRUE) continue;
        size_t n = 0;
        for (unsigned i = 0; i < message.count; ++i)
            n += sensing_encode(&message.frames[i], bytes + n, sizeof(bytes) - n);
        uart_write_bytes(UART_NUM_0, bytes, n);
    }
}

static bool save_registry(void)
{
    uint8_t blob[SENSING_MAP_SIZE];
    sensing_registry_export(&registry, CONFIG_SENSING_SYSTEM_ID, blob);
    if (nvs_set_blob(nvs, "map_v2", blob, sizeof(blob)) != ESP_OK || nvs_commit(nvs) != ESP_OK) {
        ++stats.nvs_errors;
        return false;
    }
    return true;
}

static void mother_control(const sensing_frame_t *f, const uint8_t mac[6], uint64_t now)
{
    if (f->type == SENSING_HELLO) {
        if (f->csi[0] == SENSING_ROLE_COLLECTOR) {
            if (collector.used && memcmp(mac, collector.mac, 6)) return;
            if (!f->seq) return;
            /* A board may have previously run satellite firmware. Retain its
             * stable NVS ID, but never schedule it for CSI in collector role. */
            int previous = sensing_registry_find(&registry, mac);
            if (previous >= 0) {
                sensing_peer_t *peer = &registry.peers[previous];
                if (peer->online || peer->pending)
                    publish_status(SENSING_OFFLINE, previous + 2, mac, now);
                peer->online = peer->pending = false;
                if (active_slot == previous) active_slot = -1;
            }
            if (!collector.used || collector.nonce != f->seq) {
                if (collector.online) publish_status(SENSING_COLLECT_OFFLINE, SENSING_COLLECTOR, collector.mac, now);
                collector.online = collector.awaiting = false;
                collector.nonce = f->seq;
                collector.next_poll = now;
                collector.poll_seq = 0;
            }
            collector.used = true;
            collector.seen_us = now;
            memcpy(collector.mac, mac, 6);
            return;
        }
        if (collector.used && !memcmp(collector.mac, mac, 6)) return;
        bool created;
        int slot = sensing_registry_offer(&registry, mac, f->seq, now, &created);
        if (slot < 0) {
            publish_status(SENSING_FULL, 0, mac, now);
            return;
        }
        if (created && !save_registry()) {
            memset(&registry.peers[slot], 0, sizeof(registry.peers[slot]));
            return;
        }
        /* REGISTER is sent later, after the current measurement/TX completes. */
    } else if (f->type == SENSING_ACK && f->session_id == mother_session) {
        int slot = sensing_registry_find(&registry, mac);
        if (slot >= 0 && f->tx_id == slot + 2 &&
            sensing_registry_ack(&registry, (unsigned)slot, f->seq))
            publish_status(SENSING_ONLINE, slot + 2, mac, now);
    }
}

static void mother_schedule(uint64_t now)
{
    const uint64_t interval = 1000000 / CONFIG_SENSING_RATE_HZ;
    const uint64_t timeout = (uint64_t)CONFIG_SENSING_TIMEOUT_MS * 1000;
    if (now >= next_snapshot) {
        for (unsigned i = 0; i < registry.capacity; ++i) {
            sensing_peer_t *p = &registry.peers[i];
            if (p->used) publish_status(p->online ? SENSING_ONLINE : SENSING_OFFLINE, i + 2, p->mac, now);
        }
        if (collector.used)
            publish_status(collector.online ? SENSING_COLLECT_ONLINE : SENSING_COLLECT_OFFLINE,
                           SENSING_COLLECTOR, collector.mac, now);
        next_snapshot = now + 5000000;
    }
    if (active_slot >= 0 && now >= deadline) {
        ++stats.timeouts;
        if (sensing_registry_miss(&registry, active_slot, CONFIG_SENSING_OFFLINE_MISSES))
            publish_status(SENSING_OFFLINE, active_slot + 2, registry.peers[active_slot].mac, now);
        active_slot = -1;
    }
    if (collector.used && now - collector.seen_us >= 5000000) {
        publish_status(SENSING_COLLECT_OFFLINE, SENSING_COLLECTOR, collector.mac, now);
        esp_now_del_peer(collector.mac);
        memset(&collector, 0, sizeof(collector));
    }
    if (collector.awaiting && now >= collector.deadline) collector.awaiting = false;
    if (active_slot >= 0 || collector.awaiting || !uxSemaphoreGetCount(tx_available)) return;
    /* Five polls/s, only after the current CSI exchange has finished. */
    if (collector.used && now >= collector.next_poll) {
        collector.next_poll = now + 200000;
        sensing_frame_t poll = frame_of(SENSING_COLLECT_POLL, SENSING_COLLECTOR, 1, collector.poll_seq + 1);
        poll.csi_len = 4;
        sensing_set_u32((uint8_t *)poll.csi, collector.nonce);
        if (ensure_peer(collector.mac) && send_frame(collector.mac, &poll)) {
            collector.poll_seq = poll.seq;
            collector.awaiting = true;
            collector.deadline = now + timeout;
            return;
        }
    }
    for (unsigned count = 0; count < registry.capacity; ++count) {
        unsigned slot = register_cursor;
        register_cursor = (register_cursor + 1) % registry.capacity;
        sensing_peer_t *p = &registry.peers[slot];
        if (p->pending && now - p->offered_us >= 3000000) p->pending = false;
        if (!p->pending || now < p->retry_us) continue;
        p->retry_us = now + 500000;
        if (!ensure_peer(p->mac)) continue;
        sensing_frame_t registration = frame_of(SENSING_REGISTER, slot + 2, 1, p->nonce);
        uint64_t lease = (interval > timeout ? interval : timeout) * registry.capacity * 3 + 1000000;
        if (lease < 5000000) lease = 5000000;
        registration.csi_len = 4;
        sensing_set_u32((uint8_t *)registration.csi, (uint32_t)(lease / 1000));
        if (send_frame(p->mac, &registration)) return;
    }
    if (now < next_send) return;
    int slot = sensing_registry_next(&registry);
    if (slot < 0) return;
    sensing_frame_t request = frame_of(SENSING_REQUEST, slot + 2, 1, ++seq);
    if (send_frame(registry.peers[slot].mac, &request)) {
        active_slot = slot;
        active_seq = request.seq;
        deadline = now + timeout;
    }
    next_send = now + interval;
}

static void satellite_schedule(uint64_t now)
{
    if (satellite.id && now >= satellite.expires_us) {
        esp_now_del_peer(satellite.mother_mac);
        satellite = (sensing_satellite_t){.nonce = nonce(), .system = CONFIG_SENSING_SYSTEM_ID};
        memset(&matcher, 0, sizeof(matcher));
        ack_pending = have_last = false;
        if (IS_COLLECTOR) xQueueReset(samples);
        next_hello = now + esp_random() % 500000;
    }
    if (ack_pending && now >= next_ack) {
        sensing_frame_t ack = frame_of(SENSING_ACK, 1, satellite.id, satellite.nonce);
        if (send_frame(satellite.mother_mac, &ack)) ack_pending = false;
        next_ack = now + 200000;
    }
    if (!satellite.id && now >= next_hello) {
        sensing_frame_t hello = frame_of(SENSING_HELLO, 1, 0, satellite.nonce);
        hello.session_id = 0;
        hello.csi_len = 1;
        hello.csi[0] = IS_COLLECTOR ? SENSING_ROLE_COLLECTOR : SENSING_ROLE_SATELLITE;
        send_frame(broadcast, &hello);
        next_hello = now + 750000 + esp_random() % 500000;
    }
}

static void collector_poll(const sensing_frame_t *poll, const uint8_t mac[6], uint64_t now)
{
    if (poll->type != SENSING_COLLECT_POLL ||
        sensing_get_u32((const uint8_t *)poll->csi) != satellite.nonce) return;
    if (satellite.id && (memcmp(mac, satellite.mother_mac, 6) || poll->session_id != satellite.session)) return;
    if (have_last && poll->seq <= last_seq) return;
    if (!ensure_peer(mac)) return;
    memcpy(satellite.mother_mac, mac, 6);
    satellite.id = SENSING_COLLECTOR;
    satellite.session = poll->session_id;
    satellite.expires_us = now + 5000000;
    sensing_frame_t report = frame_of(SENSING_COLLECT_REPORT, 1, SENSING_COLLECTOR, poll->seq);
    report.timestamp_us = now;
    report.csi_len = 8;
    sensing_set_u32((uint8_t *)report.csi, satellite.nonce);
    sensing_observation_t sample;
    while (report.csi_len + 10u <= SENSING_MAX_CSI && xQueueReceive(samples, &sample, 0) == pdTRUE) {
        if (!memcmp(sample.mac, mac, 6)) continue;
        if (!sensing_report_append(&report, &sample, now)) atomic_fetch_add(&sample_drops, 1);
    }
    sensing_set_u32((uint8_t *)report.csi + 4, atomic_load(&sample_drops));
    if (!send_frame(mac, &report)) atomic_fetch_add(&sample_drops, (report.csi_len - 8) / 10);
    last_seq = poll->seq;
    have_last = true;
}

static void collector_report(const sensing_frame_t *report, const uint8_t mac[6], uint64_t now)
{
    if (!collector.used || !collector.awaiting || now >= collector.deadline ||
        memcmp(mac, collector.mac, 6) || report->session_id != mother_session ||
        report->seq != collector.poll_seq ||
        sensing_get_u32((const uint8_t *)report->csi) != collector.nonce) return;
    collector.awaiting = false;
    collector.seen_us = now;
    if (!collector.online) publish_status(SENSING_COLLECT_ONLINE, SENSING_COLLECTOR, mac, now);
    collector.online = true;
    usb_message_t message = {.count = 1, .frames = {*report}};
    /* Timestamp in mother's clock, shared with CSI. Sample ages refer to the
     * collector's report creation; radio delay is bounded by the poll timeout. */
    message.frames[0].timestamp_us = now;
    if (xQueueSend(usb_messages, &message, 0) != pdTRUE) ++stats.usb_drops;
}

static bool expected_response(const sensing_frame_t *f, const uint8_t mac[6], uint64_t now)
{
    return active_slot >= 0 && now < deadline && f->type == SENSING_CSI &&
           f->session_id == mother_session && f->seq == active_seq &&
           f->rx_id == active_slot + 2 && f->tx_id == 1 &&
           !memcmp(mac, registry.peers[active_slot].mac, 6);
}

static void process_event(const sensing_event_t *event, uint64_t now)
{
    sensing_frame_t remote, local;
    sensing_event_t packet;
    if (event->kind == EVENT_PACKET) {
        if (!sensing_decode(event->packet, event->packet_len, &remote) ||
            remote.system_id != CONFIG_SENSING_SYSTEM_ID || remote.channel != CONFIG_SENSING_CHANNEL) {
            ++stats.invalid_packets;
            return;
        }
        if (IS_COLLECTOR) {
            collector_poll(&remote, event->source_mac, now);
            return;
        }
        if (IS_MOTHER && remote.type == SENSING_COLLECT_REPORT) {
            collector_report(&remote, event->source_mac, now);
            return;
        }
        if (IS_MOTHER && (remote.type == SENSING_HELLO || remote.type == SENSING_ACK)) {
            mother_control(&remote, event->source_mac, now);
            return;
        }
        if (!IS_MOTHER && remote.type == SENSING_REGISTER) {
            sensing_satellite_t candidate = satellite;
            if (sensing_satellite_register(&candidate, &remote, event->source_mac, now) &&
                ensure_peer(event->source_mac)) {
                if (candidate.session != satellite.session || candidate.id != satellite.id) {
                    have_last = false;
                    memset(&matcher, 0, sizeof(matcher));
                }
                satellite = candidate;
                ack_pending = true;
                next_ack = now;
            }
            return;
        }
        if (IS_MOTHER) {
            if (!expected_response(&remote, event->source_mac, now)) return;
        } else if (!sensing_satellite_request(&satellite, &remote, event->source_mac, now)) return;
    }
    if (IS_MOTHER) {
        if (active_slot < 0 || memcmp(event->source_mac, registry.peers[active_slot].mac, 6)) return;
    } else if (!satellite.id || memcmp(event->source_mac, satellite.mother_mac, 6)) return;
    if (!sensing_match(&matcher, event, now, (uint64_t)CONFIG_SENSING_TIMEOUT_MS * 1000, &packet, &local)) return;
    if (!sensing_decode(packet.packet, packet.packet_len, &remote) ||
        remote.system_id != CONFIG_SENSING_SYSTEM_ID || local.channel != CONFIG_SENSING_CHANNEL) return;
    local.seq = remote.seq;
    local.session_id = remote.session_id;
    if (IS_MOTHER) {
        if (!expected_response(&remote, packet.source_mac, now)) return;
        local.rx_id = 1;
        local.tx_id = remote.rx_id;
        usb_message_t message = {.count = 2, .frames = {remote, local}};
        if (xQueueSend(usb_messages, &message, 0) != pdTRUE) ++stats.usb_drops;
        else ++stats.pairs;
        registry.peers[active_slot].misses = 0;
        active_slot = -1;
    } else {
        if (!sensing_satellite_request(&satellite, &remote, packet.source_mac, now) ||
            (have_last && remote.seq == last_seq && now - last_response < 1000000)) return;
        local.rx_id = satellite.id;
        local.tx_id = 1;
        if (send_frame(satellite.mother_mac, &local)) {
            have_last = true;
            last_seq = remote.seq;
            last_response = now;
        }
    }
}

static void worker(void *arg)
{
    (void)arg;
    sensing_event_t event;
    next_hello = esp_timer_get_time() + esp_random() % 500000;
    for (;;) {
        uint64_t now = esp_timer_get_time();
        if (IS_MOTHER) mother_schedule(now);
        else satellite_schedule(now);
        if (xQueueReceive(events, &event, pdMS_TO_TICKS(1)) == pdTRUE) {
            now = esp_timer_get_time();
            if (now - event.captured_us < (uint64_t)CONFIG_SENSING_TIMEOUT_MS * 1000)
                process_event(&event, now);
        }
    }
}

void app_main(void)
{
    esp_log_level_set("*", ESP_LOG_NONE);
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    sensing_registry_init(&registry, CONFIG_SENSING_MAX_SATELLITES);
    if (IS_MOTHER) {
        ESP_ERROR_CHECK(nvs_open("sensing", NVS_READWRITE, &nvs));
        uint8_t blob[SENSING_MAP_SIZE];
        size_t size = sizeof(blob);
        if (nvs_get_blob(nvs, "map_v2", blob, &size) == ESP_OK)
            sensing_registry_import(&registry, CONFIG_SENSING_SYSTEM_ID, blob, size);
    }
    events = xQueueCreate(32, sizeof(sensing_event_t));
    if (IS_COLLECTOR) {
        samples = xQueueCreate(64, sizeof(sensing_observation_t));
        ESP_ERROR_CHECK(samples ? ESP_OK : ESP_ERR_NO_MEM);
    }
    tx_available = xSemaphoreCreateBinary();
    ESP_ERROR_CHECK(events && tx_available ? ESP_OK : ESP_ERR_NO_MEM);
    xSemaphoreGive(tx_available);
    if (IS_MOTHER) {
        usb_messages = xQueueCreate(16, sizeof(usb_message_t));
        ESP_ERROR_CHECK(usb_messages ? ESP_OK : ESP_ERR_NO_MEM);
        uart_config_t uart = {
            .baud_rate = 921600, .data_bits = UART_DATA_8_BITS,
            .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
            .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
        };
        ESP_ERROR_CHECK(uart_param_config(UART_NUM_0, &uart));
        ESP_ERROR_CHECK(uart_set_pin(UART_NUM_0, 1, 3, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
        ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0, 256, 4096, 0, NULL, 0));
        ESP_ERROR_CHECK(xTaskCreate(usb_writer, "csi_usb", 4096, NULL, 4, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
    }
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    wifi_init_config_t wifi = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&wifi));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_get_mac(WIFI_IF_STA, own_mac));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW20));
    ESP_ERROR_CHECK(esp_wifi_set_channel(CONFIG_SENSING_CHANNEL, WIFI_SECOND_CHAN_NONE));
    ESP_ERROR_CHECK(esp_now_init());
    ESP_ERROR_CHECK(ensure_peer(broadcast) ? ESP_OK : ESP_FAIL);
    ESP_ERROR_CHECK(esp_now_register_recv_cb(received));
    ESP_ERROR_CHECK(esp_now_register_send_cb(sent));
    wifi_csi_config_t csi = {.lltf_en = true};
    if (!IS_COLLECTOR) {
        ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi));
        ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(got_csi, NULL));
    } else {
        ESP_ERROR_CHECK(esp_wifi_set_promiscuous_rx_cb(sniffed));
    }
    wifi_promiscuous_filter_t filter = {.filter_mask = WIFI_PROMIS_FILTER_MASK_MGMT |
        (IS_COLLECTOR ? WIFI_PROMIS_FILTER_MASK_DATA : 0)};
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous_filter(&filter));
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    if (!IS_COLLECTOR) ESP_ERROR_CHECK(esp_wifi_set_csi(true));
    mother_session = nonce();
    seq = nonce();
    satellite = (sensing_satellite_t){.nonce = nonce(), .system = CONFIG_SENSING_SYSTEM_ID};
    ESP_ERROR_CHECK(xTaskCreate(worker, "csi_worker", 8192, NULL, 5, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}
