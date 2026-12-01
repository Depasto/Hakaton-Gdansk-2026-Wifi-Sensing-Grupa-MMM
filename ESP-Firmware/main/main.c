#include <stdatomic.h>
#include <stdio.h>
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
#include "nvs_flash.h"
#include "matcher.h"

#ifdef CONFIG_SENSING_ROLE_MOTHER
#define IS_MOTHER 1
#else
#define IS_MOTHER 0
#endif

typedef struct { sensing_frame_t ab, ba; } sensing_pair_t;
static QueueHandle_t events, usb_pairs;
static SemaphoreHandle_t tx_available;
static uint8_t own_mac[6], peer_mac[6];
static sensing_matcher_t matcher;
/* Inspect in a debugger; never write diagnostics to the binary UART. */
static struct {
    atomic_uint queue_drops, tx_failures;
    unsigned timeouts, invalid_packets, usb_drops, pairs;
} stats;

static void received(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (!info || !info->rx_ctrl || !data || len < SENSING_OVERHEAD ||
        len > SENSING_MAX_FRAME || memcmp(info->src_addr, peer_mac, 6) ||
        memcmp(info->des_addr, own_mac, 6)) return;
    sensing_event_t event = {
        .kind = EVENT_PACKET, .rx_timestamp = info->rx_ctrl->timestamp,
        .captured_us = esp_timer_get_time(), .packet_len = (size_t)len,
    };
    memcpy(event.packet, data, len);
    if (xQueueSend(events, &event, 0) != pdTRUE) atomic_fetch_add(&stats.queue_drops, 1);
}

static void got_csi(void *ctx, wifi_csi_info_t *info)
{
    (void)ctx;
    if (!info || !info->buf || info->len < 4 || info->len > SENSING_MAX_CSI ||
        info->len % 2 || memcmp(info->mac, peer_mac, 6) || memcmp(info->dmac, own_mac, 6)) return;
    sensing_event_t event = {
        .kind = EVENT_CSI, .rx_timestamp = info->rx_ctrl.timestamp,
        .captured_us = esp_timer_get_time(),
        .csi = {
            .type = SENSING_CSI, .rx_id = IS_MOTHER ? 1 : 2, .tx_id = IS_MOTHER ? 2 : 1,
            .rssi = info->rx_ctrl.rssi, .channel = info->rx_ctrl.channel,
            .first_word_invalid = info->first_word_invalid, .csi_len = info->len,
        },
    };
    /* 64-bit local monotonic clock at callback entry; radio timestamp is only the join key. */
    event.csi.timestamp_us = event.captured_us;
    memcpy(event.csi.csi, info->buf, info->len);
    if (xQueueSend(events, &event, 0) != pdTRUE) atomic_fetch_add(&stats.queue_drops, 1);
}

static void sent(const esp_now_send_info_t *info, esp_now_send_status_t status)
{
    (void)info;
    if (status != ESP_NOW_SEND_SUCCESS) atomic_fetch_add(&stats.tx_failures, 1);
    xSemaphoreGive(tx_available);
}

static bool send_frame(const sensing_frame_t *frame)
{
    uint8_t bytes[SENSING_MAX_FRAME];
    size_t len = sensing_encode(frame, bytes, sizeof(bytes));
    if (!len || xSemaphoreTake(tx_available, 0) != pdTRUE) return false;
    if (esp_now_send(peer_mac, bytes, len) != ESP_OK) {
        atomic_fetch_add(&stats.tx_failures, 1);
        xSemaphoreGive(tx_available);
        return false;
    }
    return true;
}

static void usb_writer(void *arg)
{
    (void)arg;
    sensing_pair_t pair;
    uint8_t bytes[2 * SENSING_MAX_FRAME];
    for (;;) {
        if (xQueueReceive(usb_pairs, &pair, portMAX_DELAY) != pdTRUE) continue;
        size_t n = sensing_encode(&pair.ab, bytes, sizeof(bytes));
        n += sensing_encode(&pair.ba, bytes + n, sizeof(bytes) - n);
        uart_write_bytes(UART_NUM_0, bytes, n);
    }
}

static void worker(void *arg)
{
    (void)arg;
    const uint64_t timeout = (uint64_t)CONFIG_SENSING_TIMEOUT_MS * 1000;
    const uint64_t interval = 1000000 / CONFIG_SENSING_RATE_HZ;
    uint64_t next_send = 0, deadline = 0, last_response = 0;
    uint32_t seq = esp_random(), last_seq = 0;
    bool active = false, have_last = false;
    sensing_event_t event, packet;
    sensing_frame_t local, remote;
    for (;;) {
        uint64_t now = esp_timer_get_time();
        if (IS_MOTHER && active && now >= deadline) {
            active = false;
            ++stats.timeouts;
        }
        if (IS_MOTHER && !active && now >= next_send) {
            sensing_frame_t request = {
                .type = SENSING_REQUEST, .seq = ++seq, .rx_id = 2, .tx_id = 1,
                .channel = CONFIG_SENSING_CHANNEL,
            };
            if (send_frame(&request)) {
                active = true;
                deadline = now + timeout;
            }
            next_send = now + interval;
        }
        if (xQueueReceive(events, &event, pdMS_TO_TICKS(1)) != pdTRUE) continue;
        now = esp_timer_get_time();
        if (!sensing_match(&matcher, &event, now, timeout, &packet, &local)) continue;
        if (!sensing_decode(packet.packet, packet.packet_len, &remote) ||
            remote.channel != CONFIG_SENSING_CHANNEL || local.channel != CONFIG_SENSING_CHANNEL) {
            ++stats.invalid_packets;
            continue;
        }
        local.seq = remote.seq;
        if (IS_MOTHER) {
            if (!active || now >= deadline || remote.type != SENSING_CSI ||
                remote.seq != seq || remote.rx_id != 2 || remote.tx_id != 1) continue;
            sensing_pair_t pair = {.ab = remote, .ba = local};
            if (xQueueSend(usb_pairs, &pair, 0) != pdTRUE) ++stats.usb_drops;
            else ++stats.pairs;
            active = false;
        } else {
            if (remote.type != SENSING_REQUEST ||
                (have_last && remote.seq == last_seq && now - last_response < 1000000)) continue;
            if (send_frame(&local)) {
                have_last = true;
                last_seq = remote.seq;
                last_response = now;
            }
        }
    }
}

static bool parse_mac(const char *text, uint8_t mac[6])
{
    unsigned value[6];
    char extra;
    if (sscanf(text, "%2x:%2x:%2x:%2x:%2x:%2x%c", &value[0], &value[1], &value[2],
               &value[3], &value[4], &value[5], &extra) != 6) return false;
    for (unsigned i = 0; i < 6; ++i) mac[i] = (uint8_t)value[i];
    return (mac[0] & 3) == 2; /* Locally administered unicast. */
}

void app_main(void)
{
    esp_log_level_set("*", ESP_LOG_NONE);
    ESP_ERROR_CHECK(parse_mac(IS_MOTHER ? CONFIG_SENSING_MOTHER_MAC : CONFIG_SENSING_SATELLITE_MAC,
                              own_mac) ? ESP_OK : ESP_ERR_INVALID_ARG);
    ESP_ERROR_CHECK(parse_mac(IS_MOTHER ? CONFIG_SENSING_SATELLITE_MAC : CONFIG_SENSING_MOTHER_MAC,
                              peer_mac) ? ESP_OK : ESP_ERR_INVALID_ARG);
    ESP_ERROR_CHECK(memcmp(own_mac, peer_mac, 6) ? ESP_OK : ESP_ERR_INVALID_ARG);
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    events = xQueueCreate(32, sizeof(sensing_event_t));
    tx_available = xSemaphoreCreateBinary();
    ESP_ERROR_CHECK(events && tx_available ? ESP_OK : ESP_ERR_NO_MEM);
    xSemaphoreGive(tx_available);
    if (IS_MOTHER) {
        usb_pairs = xQueueCreate(16, sizeof(sensing_pair_t));
        ESP_ERROR_CHECK(usb_pairs ? ESP_OK : ESP_ERR_NO_MEM);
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
    ESP_ERROR_CHECK(esp_wifi_set_mac(WIFI_IF_STA, own_mac));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW20));
    ESP_ERROR_CHECK(esp_wifi_set_channel(CONFIG_SENSING_CHANNEL, WIFI_SECOND_CHAN_NONE));
    ESP_ERROR_CHECK(esp_now_init());
    esp_now_peer_info_t peer = {.channel = CONFIG_SENSING_CHANNEL, .ifidx = WIFI_IF_STA};
    memcpy(peer.peer_addr, peer_mac, 6);
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    esp_now_rate_config_t rate = {.phymode = WIFI_PHY_MODE_HT20, .rate = WIFI_PHY_RATE_MCS0_LGI};
    ESP_ERROR_CHECK(esp_now_set_peer_rate_config(peer_mac, &rate));
    ESP_ERROR_CHECK(esp_now_register_recv_cb(received));
    ESP_ERROR_CHECK(esp_now_register_send_cb(sent));
    wifi_csi_config_t csi = {.lltf_en = true};
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(got_csi, NULL));
    wifi_promiscuous_filter_t filter = {.filter_mask = WIFI_PROMIS_FILTER_MASK_MGMT};
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous_filter(&filter));
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));
    ESP_ERROR_CHECK(xTaskCreate(worker, "csi_worker", 6144, NULL, 5, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}
