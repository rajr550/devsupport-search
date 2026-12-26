cmake_minimum_required(VERSION 3.20)
project(devsupport_engine VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(devsupport_engine
  src/distance.cpp
  src/format.cpp
  src/hnsw.cpp
  src/vector_store.cpp
)

find_package(Threads REQUIRED)
target_link_libraries(devsupport_engine PUBLIC Threads::Threads)

target_include_directories(devsupport_engine
  PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if(MSVC)
  target_compile_options(devsupport_engine PRIVATE /W4 /WX)
else()
  target_compile_options(devsupport_engine PRIVATE -Wall -Wextra -Wpedantic -Werror)
endif()

add_executable(search_smoke EXCLUDE_FROM_ALL benchmarks/search_smoke.cpp)
target_link_libraries(search_smoke PRIVATE devsupport_engine)

include(CTest)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  target_sources(devsupport_engine PRIVATE src/durable.cpp)
  option(BUILD_GRPC "Build vector RPC server" OFF)
  if(BUILD_GRPC)
    find_package(Protobuf REQUIRED)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(GRPC REQUIRED IMPORTED_TARGET grpc++)
    find_program(GRPC_PLUGIN grpc_cpp_plugin REQUIRED)
    set(GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
    file(MAKE_DIRECTORY "${GEN_DIR}")
    add_custom_command(OUTPUT ${GEN_DIR}/vector_index.pb.cc ${GEN_DIR}/vector_index.grpc.pb.cc
      COMMAND protobuf::protoc -I ${CMAKE_CURRENT_SOURCE_DIR}/proto --cpp_out=${GEN_DIR}
        --grpc_out=${GEN_DIR} --plugin=protoc-gen-grpc=${GRPC_PLUGIN} vector_index.proto
      DEPENDS proto/vector_index.proto)
    add_executable(vector_server src/server.cpp ${GEN_DIR}/vector_index.pb.cc ${GEN_DIR}/vector_index.grpc.pb.cc)
    target_include_directories(vector_server PRIVATE ${GEN_DIR})
    target_link_libraries(vector_server PRIVATE devsupport_engine PkgConfig::GRPC protobuf::libprotobuf)
  endif()
  option(BUILD_COMPARE "Compare ANN implementations" OFF)
  if(BUILD_COMPARE)
    add_executable(compare benchmarks/compare.cpp)
    target_link_libraries(compare PRIVATE devsupport_engine)
  endif()
endif()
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
    tests/hnsw_test.cpp
    tests/vector_store_test.cpp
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
  if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    target_sources(devsupport_engine_tests PRIVATE tests/durable_test.cpp)
  endif()
endif()
