idf_component_register(
    SRCS "main.c" "pa_bme680.c"
    INCLUDE_DIRS "."
    REQUIRES phonic_aegis_core driver esp_timer
)
