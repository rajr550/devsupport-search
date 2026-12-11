cmake_minimum_required(VERSION 3.20)
project(devsupport_engine VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(devsupport_engine
  src/format.cpp
)

target_include_directories(devsupport_engine
  PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if(MSVC)
  target_compile_options(devsupport_engine PRIVATE /W4 /WX)
else()
  target_compile_options(devsupport_engine PRIVATE -Wall -Wextra -Wpedantic -Werror)
endif()

include(CTest)
if(BUILD_TESTING)
  find_package(GTest QUIET)
  if(NOT GTest_FOUND)
    include(FetchContent)
    FetchContent_Declare(
      googletest
      URL https://github.com/google/googletest/archive/refs/tags/v1.15.2.zip
      DOWNLOAD_EXTRACT_TIMESTAMP TRUE
    )
    set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
    FetchContent_MakeAvailable(googletest)
  endif()

  add_executable(devsupport_engine_tests
    tests/format_test.cpp
  )
  target_link_libraries(devsupport_engine_tests
    PRIVATE
      devsupport_engine
      GTest::gtest_main
  )
  if(MSVC)
    target_compile_options(devsupport_engine_tests PRIVATE /W4 /WX)
  else()
    target_compile_options(devsupport_engine_tests PRIVATE -Wall -Wextra -Wpedantic -Werror)
  endif()

  add_test(NAME devsupport_engine_tests COMMAND devsupport_engine_tests)
endif()
