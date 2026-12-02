idf_component_register(SRCS "main.c" "protocol.c" "matcher.c" "network.c" "collector.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_event esp_netif esp_timer esp_driver_uart nvs_flash)
