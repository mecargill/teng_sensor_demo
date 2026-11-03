find_package(Python3 REQUIRED COMPONENTS Interpreter)

set(ADC_SAMPLE_RATE_HZ 20000 CACHE STRING "ADC input sample rate")
set(ADC_DECIMATION 10 CACHE STRING "ADC downsampling factor")
set(ADC_FIR_CUTOFF_HZ 1000 CACHE STRING "FIR cutoff frequency")
set(ADC_FIR_TAP_COUNT 127 CACHE STRING "FIR tap count; must be odd")

idf_component_register(SRCS "env_det_demo.c"
                            "adc.c"
                            "uart.c"
                            "adc_output.c"
                    INCLUDE_DIRS "."
                    PRIV_REQUIRES esp_adc esp_driver_uart esp_wifi esp_event esp_netif nvs_flash lwip)

set(ADC_FIR_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(ADC_FIR_HEADER "${ADC_FIR_DIR}/fir_taps.h")

add_custom_command(
    OUTPUT "${ADC_FIR_HEADER}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${ADC_FIR_DIR}"
    COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_LIST_DIR}/generate_fir.py"
            --sample-rate "${ADC_SAMPLE_RATE_HZ}"
            --decimation "${ADC_DECIMATION}"
            --cutoff "${ADC_FIR_CUTOFF_HZ}"
            --taps "${ADC_FIR_TAP_COUNT}"
            --output "${ADC_FIR_HEADER}"
    DEPENDS "${CMAKE_CURRENT_LIST_DIR}/generate_fir.py"
    VERBATIM
)

add_custom_target(generate_adc_fir DEPENDS "${ADC_FIR_HEADER}")
add_dependencies(${COMPONENT_LIB} generate_adc_fir)
target_include_directories(${COMPONENT_LIB} PRIVATE "${ADC_FIR_DIR}")
target_compile_definitions(${COMPONENT_LIB} PRIVATE
    ADC_SAMPLE_RATE_HZ=${ADC_SAMPLE_RATE_HZ}
)

