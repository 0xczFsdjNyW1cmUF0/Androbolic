cmake_minimum_required(VERSION 3.16)
project(androbolic_quarantine LANGUAGES C)

if(NOT ANDROID)
    message(FATAL_ERROR "Use the Android NDK toolchain to build the device helper.")
endif()

add_executable(androbolic-quarantine android_quarantine.c)
target_compile_features(androbolic-quarantine PRIVATE c_std_11)
target_compile_options(androbolic-quarantine PRIVATE -Wall -Wextra -Werror)
