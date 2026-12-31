// Blood owns the WebSocket protocol. libcurl owns TLS and the nonblocking
// connection. Each local CLI session stays on its controlling thread.
#include <curl/curl.h>
#include <stdint.h>
#include <stdio.h>

static _Thread_local CURL *connection;

void bloodstream_rt_close(void) {
    if (connection) curl_easy_cleanup(connection);
    connection = NULL;
}

int32_t bloodstream_rt_connect(uint16_t fixture_port) {
    bloodstream_rt_close();
    connection = curl_easy_init();
    if (!connection) return -1;
    char local[64];
    snprintf(local, sizeof(local), "http://127.0.0.1:%u/", (unsigned)fixture_port);
#define SET(name, value) if (curl_easy_setopt(connection, CURLOPT_##name, value)) goto failed
    SET(URL, fixture_port ? local : "https://api.openai.com/");
    if (fixture_port) { SET(PROXY, ""); }
    SET(HTTP_VERSION, CURL_HTTP_VERSION_1_1);
    SET(CONNECT_ONLY, 1L);
    SET(NOSIGNAL, 1L);
    SET(CONNECTTIMEOUT, 8L);
    SET(TIMEOUT, 10L);
    SET(TCP_NODELAY, 1L);
#undef SET
    CURLcode code = curl_easy_perform(connection);
    if (code == CURLE_OK) return 0;
    if (code == CURLE_PEER_FAILED_VERIFICATION) {
        bloodstream_rt_close();
        return -2;
    }
failed:
    bloodstream_rt_close();
    return -1;
}

// A zero count means try again. EOF and errors end this session.
int32_t bloodstream_rt_send(const uint8_t *data, size_t len) {
    if (!connection || len > INT32_MAX) return -1;
    size_t n = 0;
    CURLcode code = curl_easy_send(connection, data, len, &n);
    if (code == CURLE_AGAIN) return 0;
    return code == CURLE_OK ? (int32_t)n : -1;
}

int32_t bloodstream_rt_receive(uint8_t *data, size_t len) {
    if (!connection || len > INT32_MAX) return -1;
    size_t n = 0;
    CURLcode code = curl_easy_recv(connection, data, len, &n);
    if (code == CURLE_AGAIN) return 0;
    return code == CURLE_OK && n ? (int32_t)n : -1;
}
