// Shared HTTP setup. libcurl copies all request bytes before returning to Blood.
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <curl/curl.h>
#include <stdint.h>
#include <string.h>
#include <strings.h>
#include <stdlib.h>
#include <time.h>

// ABI shared with services/providers/routes.blood. Request kinds determine
// the media type and fixed headers independently of the chosen test endpoint.
enum { JSON = 0, WAV = 1, PCM = 2, CARTESIA = 3, ELEVENLABS = 4 };
enum { RETRY_DELAY_MS = 200 };

static uint64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

// Only retry errors before any HTTP request could have reached the provider.
// Never automatically replay a paid POST on timeout, HTTP 429, or partial output.
static int retryable(int32_t code) {
    return code == -CURLE_COULDNT_CONNECT || code == -CURLE_COULDNT_RESOLVE_HOST;
}

struct request {
    CURL *easy;
    int speech;
    curl_mime *mime;
    struct curl_slist *headers;
};

static void release(struct request *req) {
    if (req->easy) curl_easy_cleanup(req->easy);
    curl_mime_free(req->mime);
    curl_slist_free_all(req->headers);
}

static int prepare(struct request *req, const uint8_t *url, size_t url_len,
                   const uint8_t *auth, size_t auth_len, const uint8_t *body,
                   size_t body_len, const uint8_t *model, size_t model_len,
                   uint8_t format, int stream, curl_write_callback write, void *context) {
    if (!url_len || !auth_len || !body_len || memchr(url, 0, url_len) ||
        memchr(auth, 0, auth_len) || memchr(auth, '\r', auth_len) ||
        memchr(auth, '\n', auth_len)) return 0;
    if (format > ELEVENLABS || (model_len && format != JSON)) return 0;
    req->speech = format >= PCM;
    char *target = strndup((const char *)url, url_len);
    char *token = strndup((const char *)auth, auth_len);
    CURL *curl = req->easy = curl_easy_init();
    int ok = 0;
    if (!target || !token || !curl) goto done;
    req->headers = curl_slist_append(NULL, token);
    if (!req->headers) goto done;
#define SET(opt, value) if (curl_easy_setopt(curl, CURLOPT_##opt, value) != CURLE_OK) goto done
    SET(URL, target);
    SET(NOSIGNAL, 1L);
    SET(CONNECTTIMEOUT, 10L);
    SET(TIMEOUT, 60L);
    SET(WRITEFUNCTION, write);
    SET(WRITEDATA, context);
    if (model_len) {
        req->mime = curl_mime_init(curl);
        if (!req->mime) goto done;
        curl_mimepart *part = curl_mime_addpart(req->mime);
        if (!part || curl_mime_name(part, "model") ||
            curl_mime_data(part, (const char *)model, model_len)) goto done;
        if (stream) {
            part = curl_mime_addpart(req->mime);
            if (!part || curl_mime_name(part, "stream") ||
                curl_mime_data(part, "true", CURL_ZERO_TERMINATED)) goto done;
        }
        part = curl_mime_addpart(req->mime);
        if (!part || curl_mime_name(part, "file") || curl_mime_filename(part, "audio.wav") ||
            curl_mime_type(part, "audio/wav") || curl_mime_data(part, (const char *)body, body_len)) goto done;
        SET(MIMEPOST, req->mime);
    } else {
        const char *content = format == WAV ? "Content-Type: audio/wav" : "Content-Type: application/json";
        struct curl_slist *h = curl_slist_append(req->headers, content);
        if (!h) goto done;
        req->headers = h;
        if (format == CARTESIA) {
            h = curl_slist_append(req->headers, "Cartesia-Version: 2026-08-14");
            if (!h) goto done;
            req->headers = h;
        }
        SET(POSTFIELDSIZE, (long)body_len);
        SET(COPYPOSTFIELDS, (const char *)body);
    }
    SET(HTTPHEADER, req->headers);
#undef SET
    ok = 1;
done:
    free(target);
    free(token);
    return ok;
}

struct response { uint8_t *data; size_t capacity, used; };

static size_t append(char *src, size_t size, size_t count, void *context) {
    struct response *out = context;
    if (!size || count > (out->capacity - out->used) / size) return 0;
    size_t n = count * size;
    memcpy(out->data + out->used, src, n);
    out->used += n;
    return n;
}

static int32_t result(CURL *easy, CURLcode code) {
    long status;
    if (code) return -(int32_t)code;
    if (curl_easy_getinfo(easy, CURLINFO_RESPONSE_CODE, &status) || !status) return -1;
    return (int32_t)status;
}

// Some gateways return a 200 JSON or HTML error. Never pass it on as PCM.
static int speech_content_ok(struct request *req) {
    if (!req->speech) return 1;
    char *type = NULL;
    if (curl_easy_getinfo(req->easy, CURLINFO_CONTENT_TYPE, &type)) return 0;
    if (!type) return 1; // Preserve compatibility with untyped raw PCM endpoints.
    size_t n = strcspn(type, "; \t");
    return (n == 9 && !strncasecmp(type, "audio/pcm", n)) ||
           (n == 24 && !strncasecmp(type, "application/octet-stream", n));
}

// A nonempty model selects WAV multipart.
int32_t bloodstream_post(const uint8_t *url, size_t url_len, const uint8_t *auth,
                         size_t auth_len, const uint8_t *body, size_t body_len,
                         const uint8_t *model, size_t model_len, uint8_t format, uint8_t *dst,
                         size_t capacity, uint64_t *used) {
    struct response out = {dst, capacity, 0};
    struct request req = {0};
    int32_t status = -1;
    if (prepare(&req, url, url_len, auth, auth_len, body, body_len, model,
                model_len, format, 0, append, &out)) {
        status = result(req.easy, curl_easy_perform(req.easy));
        if (retryable(status) && !out.used) {
            const struct timespec delay = {.tv_nsec = RETRY_DELAY_MS * 1000000};
            nanosleep(&delay, NULL);
            status = result(req.easy, curl_easy_perform(req.easy));
        }
        if (status >= 200 && status < 300 && !speech_content_ok(&req))
            status = -CURLE_BAD_CONTENT_ENCODING;
    }
    *used = out.used;
    release(&req);
    return status;
}

// Each stream has its own multi handle. Only its caller's poll drives it.
// Opaque job IDs keep stale cancel calls from freeing a recycled pointer.
struct stream {
    struct request req;
    CURLM *multi;
    uint64_t id;
    int32_t status;
    int paused;
    uint64_t retry_at;
    size_t start, end;
    uint8_t data[4 * CURL_MAX_WRITE_SIZE];
    struct stream *next;
};
static _Thread_local struct stream *active;
static _Thread_local uint64_t next_id;

static size_t receive(char *src, size_t size, size_t count, void *context) {
    struct stream *s = context;
    if (!size || count > CURL_MAX_WRITE_SIZE / size) return 0;
    size_t n = count * size;
    int32_t http = result(s->req.easy, CURLE_OK);
    // Do not deliver an HTTP error page to the speaker or SSE decoder.
    if (http < 200 || http >= 300) return n;
    if (!speech_content_ok(&s->req)) {
        s->status = -CURLE_BAD_CONTENT_ENCODING;
        return 0;
    }
    if (n > sizeof(s->data) - s->end) {
        s->paused = 1;
        return CURL_WRITEFUNC_PAUSE;
    }
    memcpy(s->data + s->end, src, n);
    s->end += n;
    return n;
}

uint64_t bloodstream_begin(const uint8_t *url, size_t url_len, const uint8_t *auth,
                           size_t auth_len, const uint8_t *body, size_t body_len,
                           const uint8_t *model, size_t model_len, uint8_t format) {
    struct stream *s = calloc(1, sizeof *s);
    if (!s) return 0;
    s->multi = curl_multi_init();
    if (!s->multi || !prepare(&s->req, url, url_len, auth, auth_len, body, body_len,
                              model, model_len, format, 1, receive, s) ||
        curl_multi_add_handle(s->multi, s->req.easy) != CURLM_OK) {
        release(&s->req);
        if (s->multi) curl_multi_cleanup(s->multi);
        free(s);
        return 0;
    }
    s->next = active;
    active = s;
    s->id = ++next_id;
    return s->id;
}

void bloodstream_cancel(uint64_t id) {
    struct stream **link = &active;
    while (*link && (*link)->id != id) link = &(*link)->next;
    if (!*link) return;
    struct stream *s = *link;
    *link = s->next;
    curl_multi_remove_handle(s->multi, s->req.easy);
    release(&s->req);
    curl_multi_cleanup(s->multi);
    free(s);
}

// 0 means pending or bytes delivered. Return HTTP status or negative curl error
// only after buffered bytes have drained. The caller owns cancellation on EOF.
int32_t bloodstream_poll(uint64_t id, uint8_t *dst, size_t capacity, uint64_t *used) {
    *used = 0;
    struct stream *s = active;
    while (s && s->id != id) s = s->next;
    if (!s || !capacity) return -1;
    if (s->start == s->end) {
        if (s->status) return s->status;
        if (s->retry_at && now_ms() < s->retry_at) return 0;
        s->start = s->end = 0;
        if (s->paused) {
            s->paused = 0;
            if (curl_easy_pause(s->req.easy, CURLPAUSE_CONT) != CURLE_OK) return -1;
        }
        int running;
        if (curl_multi_perform(s->multi, &running) != CURLM_OK) return -1;
        if (!running && !s->status) {
            int remaining;
            CURLMsg *msg = curl_multi_info_read(s->multi, &remaining);
            s->status = msg && msg->msg == CURLMSG_DONE ? result(s->req.easy, msg->data.result) : -1;
            if (!s->retry_at && retryable(s->status)) {
                if (curl_multi_remove_handle(s->multi, s->req.easy) != CURLM_OK ||
                    curl_multi_add_handle(s->multi, s->req.easy) != CURLM_OK)
                    return -1;
                s->retry_at = now_ms() + RETRY_DELAY_MS;
                s->status = 0;
            }
        }
    }
    size_t n = s->end - s->start;
    if (!n) return s->status;
    if (n > capacity) n = capacity;
    memcpy(dst, s->data + s->start, n);
    s->start += n;
    *used = n;
    return 0;
}
