cmake_minimum_required(VERSION 3.20)
project(proxygenPeer LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(src "${CMAKE_CURRENT_SOURCE_DIR}/../src")
add_library(Folly::folly_io_coro_transport INTERFACE IMPORTED GLOBAL)
set_target_properties(Folly::folly_io_coro_transport PROPERTIES INTERFACE_LINK_LIBRARIES "${CMAKE_CURRENT_SOURCE_DIR}/../prefix/lib/libfolly.dylib")
add_subdirectory("${src}" proxygen EXCLUDE_FROM_ALL)
set(devious "${src}/proxygen/lib/http/coro/server/samples/devious")
set(baton "${src}/proxygen/httpserver/samples/hq/devious")
add_executable(batonserver "${devious}/DeviousBatonServer.cpp" "${baton}/DeviousBaton.cpp" "${baton}/DeviousBatonWtHandler.cpp")
add_executable(batonclient "${devious}/client/DeviousBatonClient.cpp" "${baton}/DeviousBaton.cpp")
foreach(exe IN ITEMS batonserver batonclient)
  target_compile_definitions(${exe} PRIVATE GLOG_USE_GLOG_EXPORT)
  target_include_directories(${exe} PRIVATE "${src}" "${CMAKE_CURRENT_BINARY_DIR}/proxygen/generated")
  target_link_libraries(${exe} PRIVATE proxygen_http_coro_server_coro_httpserver proxygen_http_coro_client_http_connector proxygen_coro proxygen_webtransport)
endforeach()

# The sample has no QUIC version flag. Build an additional client configured
# through the existing mvfst public API, retaining the unmodified binaries.
set(connector "${src}/proxygen/lib/http/coro/client/HTTPCoroConnector.cpp")
file(READ "${connector}" client)
string(REPLACE "quicClient->setHostname(hostname);"
               "quicClient->setSupportedVersions({quic::QuicVersion::QUIC_V1});\n  quicClient->setHostname(hostname);"
               client_v1 "${client}")
if(client_v1 STREQUAL client)
  message(FATAL_ERROR "Expected Proxygen QUIC connector call was not found")
endif()
file(GENERATE OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/V1Connector.cpp" CONTENT "${client_v1}")
add_executable(batonclientv1 "${devious}/client/DeviousBatonClient.cpp" "${baton}/DeviousBaton.cpp"
               "${CMAKE_CURRENT_BINARY_DIR}/V1Connector.cpp")
target_compile_definitions(batonclientv1 PRIVATE GLOG_USE_GLOG_EXPORT)
target_include_directories(batonclientv1 PRIVATE "${src}" "${CMAKE_CURRENT_BINARY_DIR}/proxygen/generated")
target_link_libraries(batonclientv1 PRIVATE proxygen_http_coro_server_coro_httpserver proxygen_http_coro_client_http_connector proxygen_coro proxygen_webtransport)
