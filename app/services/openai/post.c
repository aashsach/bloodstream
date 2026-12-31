// Shared HTTP setup. libcurl copies all request bytes before returning to Blood.
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <curl/curl.h>
#include <stdint.h>
#include <stdatomic.h>
#include <string.h>
#include <strings.h>
#include <stdlib.h>
#include <time.h>

// ABI shared with services/providers/routes.blood. Request kinds determine
// the media type and fixed headers independently of the chosen test endpoint.
enum { JSON = 0, WAV = 1, PCM = 2, CARTESIA = 3, ELEVENLABS = 4 };
enum { RETRY_DELAY_MS = 200 };

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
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

// A multi handle belongs to one dispatcher thread. Blood owns the poller,
// libcurl owns its sockets. Socket callbacks publish interest changes only.
// Include space for resolver and concurrent IPv4/IPv6 connection attempts.
enum { SOCKET_LIMIT = 16, CHANGE_LIMIT = 1024, BUCKETS = 256 };
enum { IO_READ = 1, IO_WRITE = 2, IO_ERROR = 4 };
struct watch {
    curl_socket_t fd;
    uint32_t mask, ready, armed;
};
struct change {
    uint64_t id;
    int32_t fd;
    uint32_t mask;
};
static _Thread_local struct {
    struct change items[CHANGE_LIMIT];
    size_t head, end;
    int overflow;
} changes;
static _Thread_local uint64_t owner;

void bloodstream_curl_owner(uint64_t session) { owner = session; }

// Drain after each client, including cancellation. No reference to a stream
// crosses the FFI boundary, so removal events outlive their owner.
int32_t bloodstream_curl_change(uint64_t *id, int32_t *fd, uint32_t *mask) {
    if (changes.overflow) {
        changes.overflow = 0;
        changes.head = changes.end = 0;
        return -1;
    }
    if (changes.head == changes.end) return 0;
    struct change c = changes.items[changes.head++];
    *id = c.id;
    *fd = c.fd;
    *mask = c.mask;
    if (changes.head == changes.end) changes.head = changes.end = 0;
    return 1;
}

static void interest(uint64_t id, struct watch *w, uint32_t mask) {
    if (w->armed == mask) return;
    w->armed = mask;
    // A socket may close in the same batch that opened it. Suppress a stale
    // registration but retain a removal before any reuse of the same fd.
    for (size_t i = changes.end; i > changes.head; --i) {
        struct change *c = &changes.items[i-1];
        if (c->fd != w->fd) continue;
        if (c->id != id || !c->mask) break;
        c->mask = mask;
        return;
    }
    if (changes.end == CHANGE_LIMIT) { changes.overflow = 1; return; }
    changes.items[changes.end++] = (struct change){id, w->fd, mask};
}

struct stream {
    struct request req;
    CURLM *multi;
    uint64_t id, owner, deadline;
    struct watch watches[SOCKET_LIMIT];
    size_t watch_count;
    int32_t status;
    int paused;
    uint64_t retry_at;
    size_t start, end;
    uint8_t data[4 * CURL_MAX_WRITE_SIZE];
    struct stream *next;
};
static _Thread_local struct stream *active[BUCKETS];
// The list belongs to a single dispatcher. A token passed to the wrong
// thread must never resolve to another dispatcher's live request.
static _Atomic uint64_t next_id;

static struct stream *lookup(uint64_t id) {
    struct stream *s = active[id % BUCKETS];
    while (s && s->id != id) s = s->next;
    return s;
}

static int on_socket(CURL *easy, curl_socket_t fd, int what, void *user, void *socket_data) {
    (void)easy;
    (void)socket_data;
    struct stream *s = user;
    size_t i = 0;
    while (i < s->watch_count && s->watches[i].fd != fd) i++;
    if (what == CURL_POLL_REMOVE) {
        if (i < s->watch_count) {
            interest(s->id, &s->watches[i], 0);
            s->watches[i] = s->watches[--s->watch_count];
        }
        return 0;
    }
    if (i == s->watch_count) {
        if (i == SOCKET_LIMIT) return -1;
        s->watches[s->watch_count++] = (struct watch){.fd = fd};
    }
    struct watch *w = &s->watches[i];
    w->mask = 0;
    if (what == CURL_POLL_IN || what == CURL_POLL_INOUT) w->mask |= IO_READ;
    if (what == CURL_POLL_OUT || what == CURL_POLL_INOUT) w->mask |= IO_WRITE;
    w->ready &= w->mask | IO_ERROR;
    return 0;
}

static int on_timer(CURLM *multi, long ms, void *user) {
    (void)multi;
    struct stream *s = user;
    s->deadline = ms < 0 ? UINT64_MAX : now_ns() + (uint64_t)ms * 1000000;
    return 0;
}

// Do not run provider callbacks ahead of pending interruptions. Latch the
// signal until the session polls. Disarm a ready socket during backpressure.
uint64_t bloodstream_curl_ready(uint64_t id, int32_t fd, uint32_t flags) {
    struct stream *s = lookup(id);
    if (!s) return 0;
    for (size_t i = 0; i < s->watch_count; i++) {
        struct watch *w = &s->watches[i];
        if (w->fd != fd) continue;
        w->ready |= flags & (w->mask | IO_ERROR);
        if (!w->ready) return 0;
        interest(id, w, 0);
        return s->owner;
    }
    return 0;
}

uint64_t bloodstream_curl_wait(uint64_t id) {
    struct stream *s = lookup(id);
    if (!s || s->start != s->end || s->status || s->paused) return 0;
    uint64_t now = now_ns();
    if (now < s->retry_at) return s->retry_at - now;
    for (size_t i = 0; i < s->watch_count; i++)
        if (s->watches[i].ready) return 0;
    if (s->deadline == UINT64_MAX) return UINT64_MAX;
    return now < s->deadline ? s->deadline - now : 0;
}

static int callbacks(struct stream *s) {
    return curl_multi_setopt(s->multi, CURLMOPT_SOCKETDATA, s) == CURLM_OK &&
           curl_multi_setopt(s->multi, CURLMOPT_TIMERDATA, s) == CURLM_OK &&
           curl_multi_setopt(s->multi, CURLMOPT_SOCKETFUNCTION, on_socket) == CURLM_OK &&
           curl_multi_setopt(s->multi, CURLMOPT_TIMERFUNCTION, on_timer) == CURLM_OK;
}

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
    s->owner = owner;
    s->id = atomic_fetch_add_explicit(&next_id, 1, memory_order_relaxed) + 1;
    s->multi = curl_multi_init();
    if (!s->multi || !prepare(&s->req, url, url_len, auth, auth_len, body, body_len,
                              model, model_len, format, 1, receive, s) ||
        (s->owner && !callbacks(s)) ||
        curl_multi_add_handle(s->multi, s->req.easy) != CURLM_OK) {
        release(&s->req);
        if (s->multi) curl_multi_cleanup(s->multi);
        free(s);
        return 0;
    }
    s->next = active[s->id % BUCKETS];
    active[s->id % BUCKETS] = s;
    return s->id;
}

void bloodstream_cancel(uint64_t id) {
    struct stream **link = &active[id % BUCKETS];
    while (*link && (*link)->id != id) link = &(*link)->next;
    if (!*link) return;
    struct stream *s = *link;
    *link = s->next;
    curl_multi_remove_handle(s->multi, s->req.easy);
    release(&s->req);
    curl_multi_cleanup(s->multi);
    for (size_t i = 0; i < s->watch_count; i++)
        interest(id, &s->watches[i], 0);
    free(s);
}

// Process one readiness notification or expired libcurl deadline per poll.
// Other pending sockets keep wait_ns() at zero until their turn. The local
// microphone driver has no readiness queue and calls multi_perform as before.
static CURLMcode advance(struct stream *s, int *running) {
    if (!s->owner) return curl_multi_perform(s->multi, running);
    if (now_ns() >= s->deadline) {
        s->deadline = UINT64_MAX;
        return curl_multi_socket_action(s->multi, CURL_SOCKET_TIMEOUT, 0, running);
    }
    for (size_t i = 0; i < s->watch_count; i++) {
        struct watch *w = &s->watches[i];
        if (!w->ready) continue;
        int flags = 0;
        if (w->ready & IO_READ) flags |= CURL_CSELECT_IN;
        if (w->ready & IO_WRITE) flags |= CURL_CSELECT_OUT;
        if (w->ready & IO_ERROR) flags |= CURL_CSELECT_ERR;
        w->ready = 0;
        return curl_multi_socket_action(s->multi, w->fd, flags, running);
    }
    return CURLM_OK;
}

// 0 means pending or bytes delivered. Return HTTP status or negative curl error
// only after buffered bytes have drained. The caller owns cancellation on EOF.
int32_t bloodstream_poll(uint64_t id, uint8_t *dst, size_t capacity, uint64_t *used) {
    *used = 0;
    struct stream *s = lookup(id);
    if (!s || !capacity) return -1;
    if (s->start == s->end) {
        if (s->status) return s->status;
        if (s->retry_at && now_ns() < s->retry_at) return 0;
        s->start = s->end = 0;
        if (s->paused) {
            s->paused = 0;
            if (curl_easy_pause(s->req.easy, CURLPAUSE_CONT) != CURLE_OK) return -1;
            s->deadline = 0;
        }
        int running = 1;
        if (advance(s, &running) != CURLM_OK) return -1;
        if (!running && !s->status) {
            int remaining;
            CURLMsg *msg = curl_multi_info_read(s->multi, &remaining);
            s->status = msg && msg->msg == CURLMSG_DONE ? result(s->req.easy, msg->data.result) : -1;
            if (!s->retry_at && retryable(s->status)) {
                if (curl_multi_remove_handle(s->multi, s->req.easy) != CURLM_OK ||
                    curl_multi_add_handle(s->multi, s->req.easy) != CURLM_OK)
                    return -1;
                s->retry_at = now_ns() + RETRY_DELAY_MS * 1000000;
                s->status = 0;
                s->deadline = 0;
            }
        }
        for (size_t i = 0; i < s->watch_count; i++) {
            struct watch *w = &s->watches[i];
            interest(s->id, w, w->ready || s->paused || s->status ? 0 : w->mask);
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
