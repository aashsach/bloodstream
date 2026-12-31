// Synchronous libcurl bridge. All borrowed buffers live for one call only.
#include <curl/curl.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

struct response { uint8_t *data; size_t capacity, used; };

static size_t append(char *src, size_t size, size_t count, void *context) {
    struct response *out = context;
    if (!size || count > (out->capacity - out->used) / size) return 0;
    size_t n = count * size;
    memcpy(out->data + out->used, src, n);
    out->used += n;
    return n;
}

// Return HTTP status, or a negative curl error. A nonempty model selects WAV multipart.
int32_t bloodstream_post(const uint8_t *url, size_t url_len, const uint8_t *auth,
                         size_t auth_len, const uint8_t *body, size_t body_len,
                         const uint8_t *model, size_t model_len, uint8_t *dst,
                         size_t capacity, uint64_t *used) {
    struct response out = {dst, capacity, 0};
    if (memchr(url, 0, url_len) || memchr(auth, 0, auth_len) ||
        memchr(auth, '\r', auth_len) || memchr(auth, '\n', auth_len)) return -1;
    char *target = strndup((const char *)url, url_len);
    char *token = strndup((const char *)auth, auth_len);
    CURL *curl = curl_easy_init();
    curl_mime *mime = NULL;
    struct curl_slist *headers = NULL;
    long status = -1;
    if (!target || !token || !curl) goto done;
    headers = curl_slist_append(NULL, token);
    if (!headers) goto done;
#define SET(opt, value) if (curl_easy_setopt(curl, CURLOPT_##opt, value) != CURLE_OK) goto done
    SET(URL, target);
    SET(NOSIGNAL, 1L);
    SET(CONNECTTIMEOUT, 10L);
    SET(TIMEOUT, 60L);
    SET(WRITEFUNCTION, append);
    SET(WRITEDATA, &out);
    if (model_len) {
        mime = curl_mime_init(curl);
        if (!mime) goto done;
        curl_mimepart *part = curl_mime_addpart(mime);
        if (!part || curl_mime_name(part, "model") ||
            curl_mime_data(part, (const char *)model, model_len)) goto done;
        part = curl_mime_addpart(mime);
        if (!part || curl_mime_name(part, "file") || curl_mime_filename(part, "audio.wav") ||
            curl_mime_type(part, "audio/wav") || curl_mime_data(part, (const char *)body, body_len)) goto done;
        SET(MIMEPOST, mime);
    } else {
        struct curl_slist *json = curl_slist_append(headers, "Content-Type: application/json");
        if (!json) goto done;
        headers = json;
        SET(POSTFIELDSIZE, (long)body_len);
        SET(POSTFIELDS, body);
    }
    SET(HTTPHEADER, headers);
    CURLcode code = curl_easy_perform(curl);
    if (code) status = -(long)code;
    else if (curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &status)) status = -1;
    *used = out.used;
done:
    if (curl) curl_easy_cleanup(curl);
    curl_mime_free(mime);
    curl_slist_free_all(headers);
    free(target);
    free(token);
    return (int32_t)status;
}
