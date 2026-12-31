// Shared HTTP setup. libcurl copies all request bytes before returning to Blood.
#include <curl/curl.h>
#include <stdint.h>
#include <string.h>
#include <strings.h>
#include <stdlib.h>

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
                   int stream, curl_write_callback write, void *context) {
    if (!url_len || !auth_len || !body_len || memchr(url, 0, url_len) ||
        memchr(auth, 0, auth_len) || memchr(auth, '\r', auth_len) ||
        memchr(auth, '\n', auth_len)) return 0;
    static const char suffix[] = "/audio/speech";
    req->speech = url_len >= sizeof suffix - 1 &&
        !memcmp(url + url_len - (sizeof suffix - 1), suffix, sizeof suffix - 1);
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
        struct curl_slist *json = curl_slist_append(req->headers, "Content-Type: application/json");
        if (!json) goto done;
        req->headers = json;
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
    return !type || (!strncasecmp(type, "audio/pcm", 9) ||
                     !strncasecmp(type, "application/octet-stream", 24));
}

// A nonempty model selects WAV multipart.
int32_t bloodstream_post(const uint8_t *url, size_t url_len, const uint8_t *auth,
                         size_t auth_len, const uint8_t *body, size_t body_len,
                         const uint8_t *model, size_t model_len, uint8_t *dst,
                         size_t capacity, uint64_t *used) {
    struct response out = {dst, capacity, 0};
    struct request req = {0};
    int32_t status = -1;
    if (prepare(&req, url, url_len, auth, auth_len, body, body_len, model,
                model_len, 0, append, &out)) {
        status = result(req.easy, curl_easy_perform(req.easy));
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
                           const uint8_t *model, size_t model_len) {
    struct stream *s = calloc(1, sizeof *s);
    if (!s) return 0;
    s->multi = curl_multi_init();
    if (!s->multi || !prepare(&s->req, url, url_len, auth, auth_len, body, body_len,
                              model, model_len, 1, receive, s) ||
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
